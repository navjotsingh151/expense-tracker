# Onboarding the first user (multi-tenant rollout)

Order matters. Do not merge `feature/multi-tenant-auth` before step 2.

1. **Back up**: Supabase dashboard → Database → Backups (or export
   `expenses`/`categories` to CSV).
2. **Run the migration**: Supabase SQL editor → paste
   `supabase/migrations/001_multi_tenant.sql` → Run. It only adds
   columns/tables/policies; existing rows keep working.
3. **Auth settings**: Supabase → Authentication → Providers → Email on.
   Authentication → URL Configuration → Site URL
   `https://exp-tracker.streamlit.app`, Redirect URLs add
   `https://exp-tracker.streamlit.app/**` (otherwise confirmation
   emails redirect to localhost).
   Decide email confirmation: ON is safer for public signup; OFF is
   smoother for a hand-onboarded first user.
4. **Merge the branch** and reboot the Streamlit app if needed.
5. **Create your own account** on the Sign up tab (this seeds your
   default categories), then run the "claim legacy rows" SQL at the
   bottom of the migration with your email so your existing expenses
   belong to your account.
6. **Verify**: log in, confirm your months/totals/table look unchanged,
   add a test expense, log out.
7. **Onboard user #1**: send them the app URL; they sign up, get their
   own empty dashboard with default categories, and add expenses from
   the dashboard. Their data is isolated by `user_id` + RLS.

Still to come in later branches: per-user Dropbox connection (receipts
currently go to the owner's Dropbox from the dashboard dialog), per-user
Muse agent keys, Stripe subscriptions + entitlement checks.
