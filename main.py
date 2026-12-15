"""Main entry point for the Streamlit Expense Tracker app."""

from __future__ import annotations

import streamlit as st

import charts
import db_operations
import ui_components


def main() -> None:
    """Run the Streamlit expense tracker application."""
    st.set_page_config(page_title="Expense Tracker - Inc", layout="wide")

    # Global button style for a subtle 3D effect
    st.markdown(
        """
        <style>
        .stButton>button {
            border-radius: 8px;
            border: none;
            box-shadow: 0 4px 6px rgba(0,0,0,0.2);
        }
        .stButton>button:active {
            box-shadow: 0 2px 3px rgba(0,0,0,0.2);
            transform: translateY(2px);
        }
        #MainMenu {visibility: hidden;}
        footer {visibility: hidden;}
        </style>
        """,
        unsafe_allow_html=True,
    )

    conn = db_operations.get_connection()
    db_operations.init_db(conn)

    if not st.session_state.get("authenticated"):
        st.markdown(
            "<h1 style='text-align:center;'>Expense Tracker - Inc</h1>",
            unsafe_allow_html=True,
        )
        ui_components.render_login(conn)
        return

    user_id = st.session_state.get("user_id")

    # Header row: title left, actions right
    header_cols = st.columns([5, 1, 1])
    with header_cols[0]:
        st.markdown("## Expense Tracker - Inc")
    with header_cols[1]:
        if st.button("Add Expense", type="primary", use_container_width=True):
            ui_components.add_expense_form(conn, user_id)
    with header_cols[2]:
        if st.button("Logout", use_container_width=True):
            db_operations.sign_out(conn)
            for key in list(st.session_state.keys()):
                del st.session_state[key]
            if hasattr(st, "rerun"):
                st.rerun()
            else:  # pragma: no cover - legacy fallback
                st.experimental_rerun()

    # Dropbox OAuth callback: ?code=...&state=<user_id>
    _params = st.query_params if hasattr(st, "query_params") else {}
    _code = _params.get("code")
    _state = _params.get("state")
    if _code and _state == user_id:
        import os as _os
        import urllib.parse as _up
        import urllib.request as _ur
        import json as _json

        _app_url = (
            st.secrets.get("APP_URL")
            or _os.getenv("APP_URL")
            or "https://exp-tracker.streamlit.app"
        )
        _data = _up.urlencode(
            {
                "code": _code,
                "grant_type": "authorization_code",
                "redirect_uri": _app_url,
                "client_id": st.secrets.get("DROPBOX_APP_KEY")
                or _os.getenv("DROPBOX_APP_KEY"),
                "client_secret": st.secrets.get("DROPBOX_APP_SECRET")
                or _os.getenv("DROPBOX_APP_SECRET"),
            }
        ).encode()
        try:
            with _ur.urlopen(
                "https://api.dropboxapi.com/oauth2/token", data=_data
            ) as _resp:
                _tok = _json.loads(_resp.read())
            db_operations.save_dropbox_connection(
                conn, user_id, _tok["refresh_token"]
            )
            st.success("Dropbox connected.")
        except Exception as _exc:
            st.error(f"Dropbox connect failed: {_exc}")
        try:
            st.query_params.clear()
        except Exception:
            pass

    ui_components.render_agent_keys(conn, user_id)
    ui_components.render_dropbox_connect(conn, user_id)

    # Year selector plus month grid for the selected year
    selected_month = ui_components.render_year_month_picker(conn, user_id)

    if st.session_state.pop("expense_added", False):
        st.success("Expense added.")

    # Yearly summary for the selected year (collapsed until opened)
    selected_year = st.session_state.get("selected_year")
    if selected_year:
        ui_components.render_yearly_summary(conn, int(selected_year), user_id)

    # Fetch and display data for the selected month
    monthly_df = db_operations.get_expenses_by_month(
        conn, selected_month, user_id
    )
    ui_components.render_kpi_cards(conn, selected_month, monthly_df, user_id)
    chart_cols = st.columns(2)
    with chart_cols[0]:
        st.markdown("**Spending by category**")
        charts.plot_category_chart(monthly_df)
    with chart_cols[1]:
        st.markdown("**Cumulative spending**")
        charts.plot_cumulative_chart(monthly_df)
    ui_components.render_monthly_summary(
        conn, selected_month, monthly_df, user_id
    )
    ui_components.render_expense_table(monthly_df, selected_month)


if __name__ == "__main__":
    main()
