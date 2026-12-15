-- 001_multi_tenant.sql
-- Turn the single-user expense tracker into a multi-tenant app.
-- Run this once in the Supabase SQL editor BEFORE merging the
-- feature/multi-tenant-auth branch. It is additive: existing rows keep
-- working (user_id stays NULL for legacy data until you claim them, see
-- step 6 at the bottom).

-- 1. Ownership columns -------------------------------------------------------
alter table public.expenses
    add column if not exists user_id uuid references auth.users (id),
    add column if not exists source text not null default 'dashboard';

alter table public.categories
    add column if not exists user_id uuid references auth.users (id);

-- Category names must be unique per user, not globally.
alter table public.categories
    drop constraint if exists categories_name_key;
create unique index if not exists categories_user_name_key
    on public.categories (user_id, name);

create index if not exists expenses_user_date_idx
    on public.expenses (user_id, date);

-- 2. Profiles / subscriptions / agent keys / Dropbox connections -------------
create table if not exists public.profiles (
    id uuid primary key references auth.users (id) on delete cascade,
    email text not null,
    plan text not null default 'starter',
    subscription_status text not null default 'trialing',
    stripe_customer_id text,
    created_at timestamptz not null default now()
);

create table if not exists public.agent_keys (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users (id) on delete cascade,
    key_hash text not null unique,
    label text not null default 'Muse',
    last_used_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz not null default now()
);

create table if not exists public.dropbox_connections (
    user_id uuid primary key references auth.users (id) on delete cascade,
    refresh_token_encrypted text not null,
    folder_path text not null default '',
    connected_at timestamptz not null default now()
);

-- 3. Row Level Security ------------------------------------------------------
-- The Streamlit app and Edge Functions use server-side keys today, but RLS
-- is the safety net that makes per-user isolation real if an anon/publishable
-- key is ever used from a client.
alter table public.expenses enable row level security;
alter table public.categories enable row level security;
alter table public.profiles enable row level security;
alter table public.agent_keys enable row level security;
alter table public.dropbox_connections enable row level security;

drop policy if exists "own expenses" on public.expenses;
create policy "own expenses" on public.expenses
    for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "own categories" on public.categories;
create policy "own categories" on public.categories
    for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "own profile" on public.profiles;
create policy "own profile" on public.profiles
    for all using (auth.uid() = id) with check (auth.uid() = id);

-- agent_keys and dropbox_connections get no client policies on purpose:
-- only server-side code (service role) may touch them.

-- 4. Auto-create a profile on signup -----------------------------------------
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer set search_path = public
as $$
begin
    insert into public.profiles (id, email)
    values (new.id, new.email)
    on conflict (id) do nothing;
    return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
    after insert on auth.users
    for each row execute function public.handle_new_user();

-- 5. Default categories for a new user ---------------------------------------
create or replace function public.seed_default_categories(p_user_id uuid)
returns void
language sql
security definer set search_path = public
as $$
    insert into public.categories (name, user_id)
    select name, p_user_id from (values
        ('GROCERY'), ('FUEL'), ('RESTAURANT'), ('SHOPPING-GIFTS'),
        ('PHONE EXPENSE'), ('PRESTO'), ('HOME INTERNET'),
        ('BRAMPTON HOME RENT'), ('PHONE BILL'), ('HOTEL'),
        ('PAY-BY-CASH'), ('GOLD'), ('HOUSE INSURANCE'), ('EVENTS'),
        ('OFFICE SUPPLIES'), ('DOORDASH - FOOD'), ('UBER - FOOD'),
        ('TRAVEL'), ('MEDICINE')
    ) as defaults(name)
    on conflict (user_id, name) do nothing;
$$;

-- 6. Claim legacy rows (run manually after creating your own account) --------
-- Replace the email, uncomment, and run once so your existing expenses and
-- categories belong to your new Supabase Auth user:
--
-- Signing up seeds the same 19 categories, so first delete the seeded
-- copies that duplicate a legacy category (they have no expenses yet),
-- otherwise claiming the legacy rows hits the unique (user_id, name) index:
--
-- delete from public.categories seeded
-- where seeded.user_id = (select id from auth.users where email = 'you@example.com')
--   and exists (
--       select 1 from public.categories legacy
--       where legacy.user_id is null and legacy.name = seeded.name
--   );
--
-- update public.expenses
-- set user_id = (select id from auth.users where email = 'you@example.com')
-- where user_id is null;
--
-- update public.categories
-- set user_id = (select id from auth.users where email = 'you@example.com')
-- where user_id is null;
