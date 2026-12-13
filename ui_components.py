"""UI components for the Streamlit Expense Tracker app."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st
from supabase import Client

import db_operations
import dropbox_upload


def _debug(msg: str) -> None:
    """Print and display a debug message."""
    print(msg)
    st.write(msg)


def _rerun() -> None:
    """Rerun the Streamlit app supporting legacy and new APIs."""
    if hasattr(st, "rerun"):
        st.rerun()
    else:  # pragma: no cover - legacy fallback
        st.experimental_rerun()


def render_login(conn: Client) -> None:
    """Display a login form and set session state on success."""

    st.title("Login")
    username = st.text_input("Username")
    password = st.text_input("Password", type="password")
    if st.button("Login"):
        if db_operations.validate_user(conn, username, password):
            st.session_state["authenticated"] = True
            _rerun()
        else:
            st.error("Invalid credentials")

MONTH_NAMES = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]


def _parse_month_label(label: str) -> Optional[dt.date]:
    """Parse a ``MMM-YY`` month label into the first day of that month."""
    try:
        return dt.datetime.strptime(label, "%b-%y").date().replace(day=1)
    except (TypeError, ValueError):
        return None


def _month_label(year: int, month: int) -> str:
    """Return the ``MMM-YY`` label used by the database helpers."""
    return dt.date(year, month, 1).strftime("%b-%y")


def render_year_month_picker(conn) -> Optional[str]:
    """Render a year selector plus a 12-month grid.

    Only the selected year's months are shown, so the home page stays the
    same height no matter how much history accumulates. Months without
    expenses are visible but disabled. Returns the selected month as a
    ``MMM-YY`` label, matching ``db_operations.get_expenses_by_month``.
    """
    months_df = db_operations.get_month_totals(conn)

    totals = {}
    if months_df is not None and not months_df.empty:
        for label, total in zip(
            months_df.get("month", []), months_df.get("total", [])
        ):
            parsed = _parse_month_label(label)
            if parsed is not None:
                totals[(parsed.year, parsed.month)] = float(total)

    today = dt.date.today()
    # Always offer the current year, even before its first expense exists.
    years = sorted({year for year, _ in totals} | {today.year})

    selected = _parse_month_label(st.session_state.get("selected_month", ""))
    if selected is None or (selected.year, selected.month) not in totals:
        latest = max(totals) if totals else (today.year, today.month)
        selected = dt.date(latest[0], latest[1], 1)
        st.session_state["selected_month"] = _month_label(
            selected.year, selected.month
        )

    if st.session_state.get("selected_year") not in years:
        st.session_state["selected_year"] = selected.year

    year = st.session_state["selected_year"]

    # Year pills as plain buttons: st.segmented_control is not available
    # in older Streamlit versions and raised AttributeError in production.
    year_cols = st.columns(len(years))
    for col, candidate in zip(year_cols, years):
        with col:
            if st.button(
                str(candidate),
                key=f"year_{candidate}",
                type="primary" if candidate == year else "secondary",
                use_container_width=True,
            ):
                st.session_state["selected_year"] = candidate
                months_in_year = [m for (y, m) in totals if y == candidate]
                month = max(months_in_year) if months_in_year else today.month
                st.session_state["selected_month"] = _month_label(candidate, month)
                _rerun()

    if year != selected.year:
        months_in_year = [m for (y, m) in totals if y == year]
        month = max(months_in_year) if months_in_year else today.month
        selected = dt.date(year, month, 1)
        st.session_state["selected_month"] = _month_label(year, month)

    for row_start in range(1, 13, 4):
        cols = st.columns(4)
        for offset, col in enumerate(cols):
            month = row_start + offset
            total = totals.get((year, month))
            is_selected = (year, month) == (selected.year, selected.month)
            label = MONTH_NAMES[month - 1]
            if total is not None:
                label += f"\n${total:,.0f}"
            with col:
                if st.button(
                    label,
                    key=f"month_{year}_{month}",
                    type="primary" if is_selected else "secondary",
                    disabled=total is None,
                    use_container_width=True,
                ):
                    st.session_state["selected_month"] = _month_label(year, month)
                    _rerun()

    return st.session_state.get("selected_month")


# Backwards-compatible alias for the previous name.
render_month_tiles = render_year_month_picker


def add_expense_form(conn) -> None:
    """Render a form for adding a new expense."""
    st.subheader("Add Expense")
    with st.form("expense_form", clear_on_submit=True):
        amount_str: str = st.text_input(
            "Amount", value="", placeholder="Enter amount", key="amount_input"
        )
        categories = db_operations.get_categories(conn)
        category = st.selectbox("Category", categories)
        new_category = st.text_input("New Category (uppercase)")
        add_cat = st.form_submit_button("Add Category")
        if add_cat and new_category:
            added = db_operations.add_category(conn, new_category.strip().upper())
            if added:
                st.success("Category added.")
            else:
                st.warning("Category already exists.")
            _rerun()
        date = st.date_input("Date of expense", dt.date.today())
        receipt = st.file_uploader(
            "Upload receipt", type=["png", "jpg", "jpeg", "pdf"]
        )
        submitted = st.form_submit_button("Save Expense")
        cancel = st.form_submit_button("Cancel")
        if submitted:
            _debug("DEBUG: Save Expense clicked")
            try:
                cleaned = re.sub(r"[^0-9.]", "", amount_str)
                amount = float(cleaned)
                if amount <= 0:
                    raise ValueError
            except ValueError:
                st.error("Please enter a valid amount greater than 0.")
            else:
                receipt_url = None
                if receipt is not None:
                    _debug(f"DEBUG: Uploading receipt {receipt.name}")
                    extension = Path(receipt.name).suffix
                    category_part = re.sub(r"[^A-Za-z0-9]+", "_", category.strip())
                    date_part = date.strftime("%d-%m-%Y")
                    amount_part = f"{amount:.2f}"
                    filename = f"{category_part}-{date_part}:{amount_part}{extension}"
                    receipt_url = dropbox_upload.upload_file(receipt, filename)
                    _debug(f"DEBUG: Receipt URL returned: {receipt_url}")
                db_operations.add_expense(conn, amount, category, date, receipt_url)
                _debug("DEBUG: Expense saved to database")
                st.success("Expense added.")
                st.session_state["show_add_expense"] = False
                _rerun()
        elif cancel:
            st.session_state["show_add_expense"] = False
            _rerun()


def render_expense_table(df: pd.DataFrame) -> None:
    """Display an HTML table of expenses and the total for the month."""
    if df.empty:
        st.info("No expenses for this month.")
        return
    df_display = df.copy()
    df_display["date"] = pd.to_datetime(df_display["date"]).dt.strftime("%Y-%m-%d")
    total = df_display["amount"].sum()
    df_display.rename(
        columns=lambda c: "".join(word.capitalize() for word in c.split("_")),
        inplace=True,
    )
    st.markdown(
        """
        <style>
        table.expense-table {width: 100%; border-collapse: collapse;}
        table.expense-table th {background-color: #f0f2f6; text-align: left;}
        table.expense-table td, table.expense-table th {border: 1px solid #ddd; padding: 4px 8px;}
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(
        df_display.to_html(index=False, classes="expense-table"), unsafe_allow_html=True
    )
    st.markdown(f"**Total: ${total:.2f}**")