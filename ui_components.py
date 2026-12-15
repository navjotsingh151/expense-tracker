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
    """Log to the server console only; never shown on the page."""
    print(msg)


def _rerun() -> None:
    """Rerun the Streamlit app supporting legacy and new APIs."""
    if hasattr(st, "rerun"):
        st.rerun()
    else:  # pragma: no cover - legacy fallback
        st.experimental_rerun()


def render_login(conn: Client) -> None:
    """Display login / sign-up forms and set session state on success."""

    _, center, _ = st.columns([1, 2, 1])
    with center:
        login_tab, signup_tab = st.tabs(["Login", "Sign up"])
        with login_tab:
            email = st.text_input("Email", key="login_email")
            password = st.text_input(
                "Password", type="password", key="login_password"
            )
            if st.button("Login", type="primary"):
                user_id = db_operations.sign_in(conn, email.strip(), password)
                if user_id:
                    st.session_state["authenticated"] = True
                    st.session_state["user_id"] = user_id
                    st.session_state["username"] = email.strip()
                    _rerun()
                else:
                    st.error("Invalid email or password.")
        with signup_tab:
            new_email = st.text_input("Email", key="signup_email")
            new_password = st.text_input(
                "Password (min 6 characters)",
                type="password",
                key="signup_password",
            )
            if st.button("Create account", type="primary"):
                if len(new_password) < 6:
                    st.error("Password must be at least 6 characters.")
                elif db_operations.sign_up(
                    conn, new_email.strip(), new_password
                ):
                    st.success(
                        "Account created. If email confirmation is on, "
                        "confirm from your inbox, then log in."
                    )
                else:
                    st.error("Could not create account. Try logging in.")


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


def render_year_month_picker(conn, user_id=None) -> Optional[str]:
    """Render a year selector plus a 12-month grid.

    Only the selected year's months are shown, so the home page stays the
    same height no matter how much history accumulates. Months without
    expenses are visible but disabled. Returns the selected month as a
    ``MMM-YY`` label, matching ``db_operations.get_expenses_by_month``.
    """
    months_df = db_operations.get_month_totals(conn, user_id)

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


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _category_breakdown(df: pd.DataFrame) -> pd.DataFrame:
    """Total and share per category, highest first."""
    if df.empty:
        return pd.DataFrame(columns=["Category", "Total", "Share"])
    grouped = (
        df.groupby("category")["amount"].sum().sort_values(ascending=False)
    )
    total = grouped.sum()
    return pd.DataFrame(
        {
            "Category": grouped.index,
            "Total": grouped.values,
            "Share": (grouped.values / total * 100) if total else 0,
        }
    )


def render_kpi_cards(conn, month_label: str, df: pd.DataFrame, user_id=None) -> None:
    """At-a-glance KPI cards for the selected month."""
    parsed = _parse_month_label(month_label)
    total = float(df["amount"].sum()) if df is not None and not df.empty else 0.0
    count = len(df) if df is not None else 0

    delta = None
    if parsed is not None:
        prev_year = parsed.year - (1 if parsed.month == 1 else 0)
        prev_month = 12 if parsed.month == 1 else parsed.month - 1
        prev_df = db_operations.get_expenses_by_month(
            conn, _month_label(prev_year, prev_month), user_id
        )
        prev_total = float(prev_df["amount"].sum()) if not prev_df.empty else 0.0
        if prev_total:
            delta = f"{(total - prev_total) / prev_total * 100:+.1f}% vs prev month"

    days_in_month = (
        dt.date(parsed.year + (parsed.month == 12), parsed.month % 12 + 1, 1)
        - dt.date(parsed.year, parsed.month, 1)
    ).days if parsed else 30

    if count:
        breakdown = _category_breakdown(df)
        top = breakdown.iloc[0]
        top_label = f"{top['Category']} {_money(float(top['Total']))}"
        top_delta = f"{float(top['Share']):.0f}% of month"
    else:
        top_label, top_delta = "—", None

    cols = st.columns(4)
    cols[0].metric("Month total", _money(total), delta=delta)
    cols[1].metric("Expenses", f"{count}")
    cols[2].metric("Avg / day", _money(total / days_in_month))
    cols[3].metric("Top category", top_label, delta=top_delta, delta_color="off")


def render_yearly_summary(conn, year: int, user_id=None) -> None:
    """Expandable yearly expense summary for the selected year."""
    with st.expander(f"{year} yearly summary"):
        df = db_operations.get_expenses_by_year(conn, year, user_id)
        if df.empty:
            st.info(f"No expenses recorded in {year}.")
            return

        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        total = float(df["amount"].sum())
        monthly = df.groupby(df["date"].dt.month)["amount"].agg(["sum", "count"])
        active_months = len(monthly)
        highest_month = int(monthly["sum"].idxmax())

        cols = st.columns(4)
        cols[0].metric("Year total", _money(total))
        cols[1].metric("Avg / active month", _money(total / active_months))
        cols[2].metric(
            "Highest month",
            f"{MONTH_NAMES[highest_month - 1]} {_money(float(monthly.loc[highest_month, 'sum']))}",
        )
        cols[3].metric("Expenses", f"{len(df)}")

        st.markdown("**Month by month**")
        rows = []
        for month in range(1, 13):
            month_total = float(monthly["sum"].get(month, 0.0))
            rows.append(
                {
                    "Month": MONTH_NAMES[month - 1],
                    "Total": month_total,
                    "Expenses": int(monthly["count"].get(month, 0)),
                    "Share of year": (month_total / total * 100) if total else 0,
                }
            )
        monthly_table = pd.DataFrame(rows)
        st.dataframe(
            monthly_table.style.format(
                {"Total": "${:,.2f}", "Share of year": "{:.1f}%"}
            ),
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("**By category**")
        breakdown = _category_breakdown(df)
        st.bar_chart(breakdown.set_index("Category")["Total"])
        st.dataframe(
            breakdown.style.format({"Total": "${:,.2f}", "Share": "{:.1f}%"}),
            use_container_width=True,
            hide_index=True,
        )


def render_monthly_summary(conn, month_label: str, df: pd.DataFrame, user_id=None) -> None:
    """Expandable summary details for the selected month."""
    parsed = _parse_month_label(month_label)
    title = (
        f"{MONTH_NAMES[parsed.month - 1]} {parsed.year} summary"
        if parsed
        else "Monthly summary"
    )
    with st.expander(title):
        if df is None or df.empty:
            st.info("No expenses recorded this month.")
            return

        total = float(df["amount"].sum())
        breakdown = _category_breakdown(df)
        top = breakdown.iloc[0]
        largest = df.loc[df["amount"].idxmax()]

        delta = None
        if parsed is not None:
            prev_year = parsed.year - (1 if parsed.month == 1 else 0)
            prev_month = 12 if parsed.month == 1 else parsed.month - 1
            prev_df = db_operations.get_expenses_by_month(
                conn, _month_label(prev_year, prev_month), user_id
            )
            prev_total = float(prev_df["amount"].sum()) if not prev_df.empty else 0.0
            if prev_total:
                delta = f"{(total - prev_total) / prev_total * 100:+.1f}% vs prev month"

        days_in_month = (
            dt.date(parsed.year + (parsed.month == 12), parsed.month % 12 + 1, 1)
            - dt.date(parsed.year, parsed.month, 1)
        ).days if parsed else 30

        cols = st.columns(4)
        cols[0].metric("Month total", _money(total), delta=delta)
        cols[1].metric("Expenses", f"{len(df)}")
        cols[2].metric("Avg / day", _money(total / days_in_month))
        cols[3].metric(
            "Top category",
            f"{top['Category']} {_money(float(top['Total']))}",
            delta=f"{float(top['Share']):.0f}% of month",
            delta_color="off",
        )

        st.markdown(
            f"**Largest expense:** {_money(float(largest['amount']))} "
            f"({largest['category']}, {largest['date']})"
        )
        st.markdown("**By category**")
        st.bar_chart(breakdown.set_index("Category")["Total"])
        st.dataframe(
            breakdown.style.format({"Total": "${:,.2f}", "Share": "{:.1f}%"}),
            use_container_width=True,
            hide_index=True,
        )


def _close_add_expense() -> None:
    """Reset dialog fields for the next open.

    Bumping the form nonce gives every field a fresh widget key, so the
    previous amount/receipt/category/date never carry over (the old form
    cleared itself with clear_on_submit; the dialog must do it manually).
    """
    st.session_state["add_expense_nonce"] = (
        st.session_state.get("add_expense_nonce", 0) + 1
    )


def _rerun_app() -> None:
    """Rerun the whole app, closing any open dialog.

    A plain rerun inside a dialog only reruns the dialog fragment, which
    leaves the popup open and lets it reappear on later interactions.
    """
    try:
        st.rerun(scope="app")
    except TypeError:  # older Streamlit without scope
        _rerun()


def _add_expense_body(conn, user_id=None) -> None:
    """Add-expense fields, shared by the dialog and the inline fallback."""
    nonce = st.session_state.get("add_expense_nonce", 0)
    amount = st.number_input(
        "Amount", min_value=0.0, step=0.01, format="%.2f",
        key=f"amount_input_{nonce}",
    )
    categories = db_operations.get_categories(conn, user_id)
    category = st.selectbox("Category", categories, key=f"category_input_{nonce}")
    with st.expander("Add a new category"):
        new_category = st.text_input(
            "New Category (uppercase)", key=f"new_category_input_{nonce}"
        )
        if st.button("Add Category") and new_category:
            added = db_operations.add_category(
                conn, new_category.strip().upper(), user_id
            )
            if added:
                st.success("Category added.")
            else:
                st.warning("Category already exists.")
            _rerun()
    date = st.date_input(
        "Date of expense", dt.date.today(), key=f"date_input_{nonce}"
    )
    receipt = st.file_uploader(
        "Upload receipt", type=["png", "jpg", "jpeg", "pdf"],
        key=f"receipt_input_{nonce}",
    )
    if receipt is not None and receipt.type.startswith("image/"):
        try:
            st.image(receipt, caption=receipt.name, use_container_width=True)
        except TypeError:  # older Streamlit
            st.image(receipt, caption=receipt.name)

    cols = st.columns(2)
    with cols[0]:
        submitted = st.button(
            "Save Expense", type="primary", use_container_width=True
        )
    with cols[1]:
        cancel = st.button("Cancel", use_container_width=True)

    if submitted:
        if amount <= 0:
            st.error("Please enter a valid amount greater than 0.")
            return
        receipt_url = None
        if receipt is not None:
            _debug(f"Uploading receipt {receipt.name}")
            extension = Path(receipt.name).suffix
            category_part = re.sub(r"[^A-Za-z0-9]+", "_", category.strip())
            date_part = date.strftime("%d-%m-%Y")
            amount_part = f"{amount:.2f}"
            filename = f"{category_part}-{date_part}:{amount_part}{extension}"
            user_refresh = None
            if user_id:
                try:
                    conn_row = db_operations.get_dropbox_connection(conn, user_id)
                    if conn_row:
                        user_refresh = conn_row.get("refresh_token_encrypted")
                except Exception:
                    user_refresh = None
            receipt_url = dropbox_upload.upload_file(
                receipt, filename, refresh_token=user_refresh
            )
            _debug(f"Receipt URL returned: {receipt_url}")
        db_operations.add_expense(
            conn, amount, category, date, receipt_url, user_id
        )
        _debug("Expense saved to database")
        _close_add_expense()
        st.session_state["expense_added"] = True
        _rerun_app()
    elif cancel:
        _close_add_expense()
        _rerun_app()


def add_expense_form(conn, user_id=None) -> None:
    """Render the add-expense dialog, falling back to inline on old versions."""
    if hasattr(st, "dialog"):
        # on_dismiss resets the fields when the popup is closed via
        # X / ESC / outside click. Guarded for older Streamlit versions.
        try:
            dialog_decorator = st.dialog(
                "Add Expense", on_dismiss=_close_add_expense
            )
        except TypeError:
            dialog_decorator = st.dialog("Add Expense")

        @dialog_decorator
        def _dialog() -> None:
            _add_expense_body(conn, user_id)

        _dialog()
    else:  # pragma: no cover - legacy fallback
        st.subheader("Add Expense")
        _add_expense_body(conn, user_id)


def render_expense_table(df: pd.DataFrame, month_label: str = "") -> None:
    """Display expenses start-to-end of month, with filter and receipt links."""
    if df is None or df.empty:
        st.info("No expenses for this month.")
        return

    display = df.copy()
    display["date"] = pd.to_datetime(display["date"])
    display = display.sort_values("date", ascending=True)

    categories = sorted(display["category"].dropna().unique())
    selected = st.multiselect(
        "Filter by category", categories, default=categories,
        key=f"table_filter_{month_label}",
    )
    if selected:
        display = display[display["category"].isin(selected)]
    if display.empty:
        st.info("No expenses match the selected categories.")
        return

    total = float(display["amount"].sum())
    table = pd.DataFrame(
        {
            "Date": display["date"].dt.strftime("%Y-%m-%d"),
            "Category": display["category"].str.title(),
            "Amount": display["amount"].astype(float),
            "Receipt": display.get("receipt_url"),
        }
    )

    column_config = None
    if hasattr(st, "column_config"):
        column_config = {
            "Amount": st.column_config.NumberColumn(format="$%.2f"),
            "Receipt": st.column_config.LinkColumn(
                "Receipt", display_text="View receipt"
            ),
        }
    st.dataframe(
        table,
        use_container_width=True,
        hide_index=True,
        column_config=column_config,
    )
    st.markdown(f"**Total: {_money(total)}** ({len(table)} expenses)")

    csv_name = f"expenses-{month_label}.csv" if month_label else "expenses.csv"
    st.download_button(
        "Download CSV",
        data=table.to_csv(index=False).encode("utf-8"),
        file_name=csv_name,
        mime="text/csv",
    )


def render_agent_keys(conn, user_id) -> None:
    """Self-serve Muse key management (generate / revoke)."""
    with st.expander("Muse upload key"):
        st.caption(
            "Generate a key, then paste it into your Muse's secure vault. "
            "Receipts your Muse sends with this key land in your dashboard. "
            "The key is shown once -- only a hash is stored."
        )
        if st.button("Generate Muse key"):
            try:
                new_key = db_operations.create_agent_key(conn, user_id)
                st.session_state["new_agent_key"] = new_key
            except Exception as exc:
                st.error(f"Could not create key: {exc}")
        if st.session_state.get("new_agent_key"):
            st.code(st.session_state["new_agent_key"])
            st.warning("Copy it now -- it will not be shown again.")
        try:
            keys = db_operations.list_agent_keys(conn, user_id)
        except Exception:
            keys = []
        for k in keys:
            cols = st.columns([3, 2, 1])
            status = "revoked" if k.get("revoked_at") else "active"
            cols[0].write(f"{k.get('label') or 'Muse'} -- {status}")
            cols[1].write(f"created {str(k.get('created_at'))[:10]}")
            if not k.get("revoked_at") and cols[2].button(
                "Revoke", key=f"revoke_{k['id']}"
            ):
                db_operations.revoke_agent_key(conn, user_id, k["id"])
                st.rerun()


def render_dropbox_connect(conn, user_id) -> None:
    """Connect-your-own-Dropbox section (OAuth, app-folder access)."""
    import os as _os
    import urllib.parse as _up

    with st.expander("Your Dropbox"):
        try:
            row = db_operations.get_dropbox_connection(conn, user_id)
        except Exception:
            row = None
        if row:
            st.success("Dropbox connected -- receipts go to your own Dropbox.")
            if st.button("Disconnect Dropbox"):
                db_operations.delete_dropbox_connection(conn, user_id)
                st.rerun()
            return
        app_key = st.secrets.get("DROPBOX_APP_KEY") or _os.getenv("DROPBOX_APP_KEY")
        app_url = (
            st.secrets.get("APP_URL")
            or _os.getenv("APP_URL")
            or "https://exp-tracker.streamlit.app"
        )
        if not app_key:
            st.warning("Dropbox app key not configured.")
            return
        params = _up.urlencode(
            {
                "client_id": app_key,
                "response_type": "code",
                "token_access_type": "offline",
                "redirect_uri": app_url,
                "state": user_id,
            }
        )
        st.caption(
            "Connect your Dropbox so receipts are stored in your account, "
            "in the app folder only."
        )
        st.markdown(
            f"[Connect Dropbox](https://www.dropbox.com/oauth2/authorize?{params})"
        )
