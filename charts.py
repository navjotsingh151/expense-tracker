"""Chart utilities for the Streamlit Expense Tracker app."""

from __future__ import annotations

import pandas as pd
import altair as alt
import streamlit as st


def plot_category_chart(df: pd.DataFrame) -> None:
    """Horizontal bar chart of spending per category, highest first."""
    if df.empty:
        st.info("No expenses for this month.")
        return
    grouped = (
        df.groupby("category")["amount"].sum().reset_index()
        .rename(columns={"category": "Category", "amount": "Total"})
        .sort_values("Total", ascending=False)
    )
    bars = (
        alt.Chart(grouped)
        .mark_bar(color="#0F766E", cornerRadiusEnd=4)
        .encode(
            x=alt.X("Total:Q", title="Total ($)"),
            y=alt.Y("Category:N", sort="-x", title=None),
            tooltip=[
                alt.Tooltip("Category:N"),
                alt.Tooltip("Total:Q", format="$,.2f"),
            ],
        )
    )
    labels = bars.mark_text(align="left", dx=4).encode(
        text=alt.Text("Total:Q", format="$,.0f")
    )
    chart = (bars + labels).properties(height=max(220, 36 * len(grouped)))
    st.altair_chart(chart, use_container_width=True)


def plot_cumulative_chart(df: pd.DataFrame) -> None:
    """Cumulative spending through the month, by day."""
    if df.empty:
        st.info("No expenses for this month.")
        return
    daily = df.copy()
    daily["date"] = pd.to_datetime(daily["date"])
    daily = daily.groupby("date")["amount"].sum().sort_index().reset_index()
    daily["Cumulative"] = daily["amount"].cumsum()
    chart = (
        alt.Chart(daily)
        .mark_line(point=True, color="#0F766E")
        .encode(
            x=alt.X("date:T", title="Date"),
            y=alt.Y("Cumulative:Q", title="Cumulative ($)"),
            tooltip=[
                alt.Tooltip("date:T", title="Date"),
                alt.Tooltip("Cumulative:Q", format="$,.2f"),
            ],
        )
        .properties(height=320)
    )
    st.altair_chart(chart, use_container_width=True)


# Backwards-compatible alias for the previous chart name.
plot_month_bar_chart = plot_category_chart
