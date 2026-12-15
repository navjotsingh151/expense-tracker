"""Database operations for the Streamlit Expense Tracker app using Supabase."""

from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, date
from typing import List, Optional

import pandas as pd
import streamlit as st
from supabase import Client, create_client


def get_connection(url: str | None = None, key: str | None = None) -> Client:
    """Return a Supabase client.

    Parameters
    ----------
    url: str | None
        Supabase project URL. If not provided, the ``SUPABASE_URL`` secret or
        environment variable is used.
    key: str | None
        Supabase API key. If not provided, the ``SUPABASE_KEY`` secret or
        environment variable is used.
    """
    url = url or st.secrets.get("SUPABASE_URL") or os.getenv("SUPABASE_URL")
    key = key or st.secrets.get("SUPABASE_KEY") or os.getenv("SUPABASE_KEY")
    if not url or not key:
        raise ValueError("Supabase credentials not provided")
    return create_client(url, key)


def init_db(conn: Client) -> None:
    """Ensure required tables are available in Supabase.

    Supabase tables are typically managed outside the application. This
    function performs a lightweight check so the rest of the code can assume
    the tables exist.
    """

    for table in ("categories", "expenses", "users"):
        try:
            conn.table(table).select("id").limit(1).execute()
        except Exception:
            # If the table does not exist or cannot be queried, ignore the
            # error and allow Supabase to surface it later during operations.
            pass


def validate_user(conn: Client, username: str, password: str) -> bool:
    """Return True if the provided credentials are valid."""

    password_hash = hashlib.sha256(password.encode()).hexdigest()
    try:
        resp = (
            conn.table("users")
            .select("id")
            .eq("username", username)
            .eq("password", password_hash)
            .single()
            .execute()
        )
        return bool(resp.data)
    except Exception:
        return False


def sign_up(conn: Client, email: str, password: str) -> Optional[str]:
    """Create a Supabase Auth account; return the new user id or None.

    Also seeds the default category list for the new user. If email
    confirmation is enabled in Supabase, the user must confirm before
    signing in; the id is still returned when available.
    """
    app_url = (
        st.secrets.get("APP_URL")
        or os.getenv("APP_URL")
        or "https://exp-tracker.streamlit.app"
    )
    try:
        resp = conn.auth.sign_up(
            {
                "email": email,
                "password": password,
                "options": {"email_redirect_to": app_url},
            }
        )
    except Exception:
        return None
    user = getattr(resp, "user", None)
    if not user:
        return None
    try:
        conn.rpc("seed_default_categories", {"p_user_id": user.id}).execute()
    except Exception:
        pass
    return user.id


def sign_in(conn: Client, email: str, password: str) -> Optional[str]:
    """Sign in with Supabase Auth; return the user id or None."""
    try:
        resp = conn.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
    except Exception:
        return None
    user = getattr(resp, "user", None)
    return user.id if user else None


def sign_out(conn: Client) -> None:
    """Sign out of Supabase Auth, ignoring errors."""
    try:
        conn.auth.sign_out()
    except Exception:
        pass


def add_category(
    conn: Client, name: str, user_id: Optional[str] = None
) -> bool:
    """Insert a new category in uppercase if it does not already exist."""

    name = name.upper()
    try:
        conn.table("categories").insert(
            {"name": name, "user_id": user_id}
        ).execute()
        return True
    except Exception:
        # A uniqueness violation (or any other error) results in False to
        # mirror the previous behaviour.
        return False


def get_categories(
    conn: Client, user_id: Optional[str] = None
) -> List[str]:
    """Return a list of existing categories sorted alphabetically."""

    query = conn.table("categories").select("name")
    if user_id:
        query = query.eq("user_id", user_id)
    resp = query.order("name").execute()
    return [row["name"] for row in resp.data or []]


def add_expense(
    conn: Client,
    amount: float,
    category: str,
    expense_date: date,
    receipt_url: Optional[str],
    user_id: Optional[str] = None,
    source: str = "dashboard",
) -> None:
    """Insert a new expense into the database."""

    query = (
        conn.table("categories")
        .select("id")
        .eq("name", category.upper())
    )
    if user_id:
        query = query.eq("user_id", user_id)
    result = query.single().execute()
    if not result.data:
        raise ValueError("Category does not exist.")
    category_id = result.data["id"]
    conn.table("expenses").insert(
        {
            "amount": amount,
            "category_id": category_id,
            "date": expense_date.isoformat(),
            "receipt_url": receipt_url,
            "user_id": user_id,
            "source": source,
        }
    ).execute()


def get_month_totals(
    conn: Client, user_id: Optional[str] = None
) -> pd.DataFrame:
    """Return a DataFrame with months and their total expenses."""

    query = conn.table("expenses").select("date, amount")
    if user_id:
        query = query.eq("user_id", user_id)
    resp = query.execute()
    df = pd.DataFrame(resp.data)
    if df.empty:
        return df
    df["ym"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m")
    grouped = df.groupby("ym")["amount"].sum().reset_index(name="total")
    grouped["month"] = grouped["ym"].apply(
        lambda x: datetime.strptime(x, "%Y-%m").strftime("%b-%y")
    )
    grouped.sort_values("ym", inplace=True)
    return grouped[["month", "total"]]


def get_expenses_by_month(
    conn: Client, month: str, user_id: Optional[str] = None
) -> pd.DataFrame:
    """Return expenses for a given month (MMM-YY)."""

    if not month:
        return pd.DataFrame(columns=["date", "category", "amount", "receipt_url"])
    start = datetime.strptime(month, "%b-%y")
    # Use the first day of the next month as an exclusive upper bound so
    # expenses on the final day of the selected month are included.
    end = (start + pd.offsets.MonthBegin(1)).to_pydatetime()
    query = (
        conn.table("expenses")
        .select("date, amount, receipt_url, categories(name)")
        .gte("date", start.date().isoformat())
        .lt("date", end.date().isoformat())
    )
    if user_id:
        query = query.eq("user_id", user_id)
    resp = query.order("date").execute()
    records = [
        {
            "date": r["date"],
            "category": (r.get("categories") or {}).get("name"),
            "amount": r["amount"],
            "receipt_url": r.get("receipt_url"),
        }
        for r in resp.data or []
    ]
    return pd.DataFrame(records)


def get_expenses_by_year(
    conn: Client, year: int, user_id: Optional[str] = None
) -> pd.DataFrame:
    """Return all expenses in a calendar year with category names."""
    start = date(year, 1, 1)
    end = date(year + 1, 1, 1)
    query = (
        conn.table("expenses")
        .select("date, amount, categories(name)")
        .gte("date", start.isoformat())
        .lt("date", end.isoformat())
    )
    if user_id:
        query = query.eq("user_id", user_id)
    resp = query.order("date").execute()
    records = [
        {
            "date": r["date"],
            "category": (r.get("categories") or {}).get("name"),
            "amount": r["amount"],
        }
        for r in resp.data or []
    ]
    return pd.DataFrame(records, columns=["date", "category", "amount"])


def _hash_agent_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_agent_key(conn: Client, user_id: str, label: str = "Muse") -> str:
    """Generate a per-user Muse key; only its hash is stored.

    Returns the plaintext key once -- it cannot be shown again.
    """
    key = "etk_" + secrets.token_urlsafe(32)
    conn.table("agent_keys").insert(
        {"user_id": user_id, "key_hash": _hash_agent_key(key), "label": label}
    ).execute()
    return key


def list_agent_keys(conn: Client, user_id: str) -> list:
    resp = (
        conn.table("agent_keys")
        .select("id,label,created_at,last_used_at,revoked_at")
        .eq("user_id", user_id)
        .order("created_at")
        .execute()
    )
    return resp.data or []


def revoke_agent_key(conn: Client, user_id: str, key_id: str) -> None:
    conn.table("agent_keys").update(
        {"revoked_at": datetime.utcnow().isoformat() + "Z"}
    ).eq("id", key_id).eq("user_id", user_id).execute()


def get_dropbox_connection(conn: Client, user_id: str):
    resp = (
        conn.table("dropbox_connections")
        .select("user_id,refresh_token_encrypted,folder_path,connected_at")
        .eq("user_id", user_id)
        .execute()
    )
    return resp.data[0] if resp.data else None


def save_dropbox_connection(conn: Client, user_id: str, refresh_token: str) -> None:
    # Interim: stored as-is in the encrypted-named column; add real
    # encryption (Fernet with a server secret) before charging strangers.
    conn.table("dropbox_connections").upsert(
        {"user_id": user_id, "refresh_token_encrypted": refresh_token}
    ).execute()


def delete_dropbox_connection(conn: Client, user_id: str) -> None:
    conn.table("dropbox_connections").delete().eq("user_id", user_id).execute()
