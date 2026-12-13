"""Database operations for the Streamlit Expense Tracker app using Supabase."""

from __future__ import annotations

import hashlib
import os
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


def add_category(conn: Client, name: str) -> bool:
    """Insert a new category in uppercase if it does not already exist."""

    name = name.upper()
    try:
        conn.table("categories").insert({"name": name}).execute()
        clear_data_cache()
        return True
    except Exception:
        # A uniqueness violation (or any other error) results in False to
        # mirror the previous behaviour.
        return False


def _fetch_categories(_conn: Client) -> List[str]:
    """Return a list of existing categories sorted alphabetically."""

    resp = _conn.table("categories").select("name").order("name").execute()
    return [row["name"] for row in resp.data or []]


def add_expense(
    conn: Client,
    amount: float,
    category: str,
    expense_date: date,
    receipt_url: Optional[str],
) -> None:
    """Insert a new expense into the database."""

    result = (
        conn.table("categories")
        .select("id")
        .eq("name", category.upper())
        .single()
        .execute()
    )
    if not result.data:
        raise ValueError("Category does not exist.")
    category_id = result.data["id"]
    conn.table("expenses").insert(
        {
            "amount": amount,
            "category_id": category_id,
            "date": expense_date.isoformat(),
            "receipt_url": receipt_url,
        }
    ).execute()
    clear_data_cache()


def _fetch_month_totals(_conn: Client) -> pd.DataFrame:
    """Return a DataFrame with months and their total expenses."""

    resp = _conn.table("expenses").select("date, amount").execute()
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


def _fetch_expenses_by_month(_conn: Client, month: str) -> pd.DataFrame:
    """Return expenses for a given month (MMM-YY)."""

    if not month:
        return pd.DataFrame(columns=["date", "category", "amount", "receipt_url"])
    start = datetime.strptime(month, "%b-%y")
    # Use the first day of the next month as an exclusive upper bound so
    # expenses on the final day of the selected month are included.
    end = (start + pd.offsets.MonthBegin(1)).to_pydatetime()
    resp = (
        _conn.table("expenses")
        .select("date, amount, receipt_url, categories(name)")
        .gte("date", start.date().isoformat())
        .lt("date", end.date().isoformat())
        .order("date")
        .execute()
    )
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


def _fetch_expenses_by_year(_conn: Client, year: int) -> pd.DataFrame:
    """Return all expenses in a calendar year with category names."""
    start = date(year, 1, 1)
    end = date(year + 1, 1, 1)
    resp = (
        _conn.table("expenses")
        .select("date, amount, categories(name)")
        .gte("date", start.isoformat())
        .lt("date", end.isoformat())
        .order("date")
        .execute()
    )
    records = [
        {
            "date": r["date"],
            "category": (r.get("categories") or {}).get("name"),
            "amount": r["amount"],
        }
        for r in resp.data or []
    ]
    return pd.DataFrame(records, columns=["date", "category", "amount"])


# --- Cached read layer -------------------------------------------------------
# Every page interaction reruns the whole script, so without caching each
# click re-queries Supabase several times. Reads are cached for 5 minutes
# and cleared immediately whenever an expense or category is added, so the
# page never shows stale totals after a save. The underscore-prefixed
# connection argument tells Streamlit not to hash the client.

_CACHE_TTL_SECONDS = 300


@st.cache_data(ttl=_CACHE_TTL_SECONDS, show_spinner=False)
def _cached_categories(_conn: Client) -> List[str]:
    return _fetch_categories(_conn)


@st.cache_data(ttl=_CACHE_TTL_SECONDS, show_spinner=False)
def _cached_month_totals(_conn: Client) -> pd.DataFrame:
    return _fetch_month_totals(_conn)


@st.cache_data(ttl=_CACHE_TTL_SECONDS, show_spinner=False)
def _cached_expenses_by_month(_conn: Client, month: str) -> pd.DataFrame:
    return _fetch_expenses_by_month(_conn, month)


@st.cache_data(ttl=_CACHE_TTL_SECONDS, show_spinner=False)
def _cached_expenses_by_year(_conn: Client, year: int) -> pd.DataFrame:
    return _fetch_expenses_by_year(_conn, year)


def clear_data_cache() -> None:
    """Drop all cached reads; called after every write."""
    for cached in (
        _cached_categories,
        _cached_month_totals,
        _cached_expenses_by_month,
        _cached_expenses_by_year,
    ):
        cached.clear()


def get_categories(conn: Client) -> List[str]:
    """Return existing categories sorted alphabetically (cached)."""
    return list(_cached_categories(conn))


def get_month_totals(conn: Client) -> pd.DataFrame:
    """Return months and their total expenses (cached)."""
    return _cached_month_totals(conn).copy()


def get_expenses_by_month(conn: Client, month: str) -> pd.DataFrame:
    """Return expenses for a given month, MMM-YY (cached)."""
    return _cached_expenses_by_month(conn, month).copy()


def get_expenses_by_year(conn: Client, year: int) -> pd.DataFrame:
    """Return all expenses in a calendar year (cached)."""
    return _cached_expenses_by_year(conn, year).copy()
