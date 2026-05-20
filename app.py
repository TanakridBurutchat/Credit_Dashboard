import io
import re
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from categorizer import CATEGORIES, Categorizer
from database import Database
from pdf_parser import PDFParser, detect_card_from_filename

DB_PATH = "credit_dashboard.db"
CATEGORY_COLORS = {
    "Food & Dining": "#F97316",
    "Shopping": "#3B82F6",
    "Travel & Transport": "#10B981",
    "Health & Beauty": "#A855F7",
    "Installation": "#6B7280",
    "Other": "#94A3B8",
}

st.set_page_config(
    page_title="Credit Card Dashboard",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def get_db():
    return Database(DB_PATH)


@st.cache_resource
def get_categorizer():
    return Categorizer()


db = get_db()
cat = get_categorizer()
cat.load_from_db(db)


# ------------------------------------------------------------------ #
# Sidebar
# ------------------------------------------------------------------ #

with st.sidebar:
    st.title("Credit Card Dashboard")
    st.divider()

    pdf_password = st.text_input(
        "PDF Password",
        type="password",
        value=st.session_state.get("pdf_password", ""),
        help="Same password for all statement PDFs",
    )
    if pdf_password:
        st.session_state["pdf_password"] = pdf_password

    st.divider()
    page = st.radio(
        "Navigate",
        ["Dashboard", "Upload Statement", "Transactions", "Settings"],
        label_visibility="collapsed",
    )

    card_names = db.get_card_names()
    if card_names:
        st.divider()
        st.caption(f"Cards: {', '.join(card_names)}")


# ------------------------------------------------------------------ #
# Helper
# ------------------------------------------------------------------ #

THAI_MONTHS = {
    "ม.ค.": 1, "มกราคม": 1, "jan": 1,
    "ก.พ.": 2, "กุมภาพันธ์": 2, "feb": 2,
    "มี.ค.": 3, "มีนาคม": 3, "mar": 3,
    "เม.ย.": 4, "เมษายน": 4, "apr": 4,
    "พ.ค.": 5, "พฤษภาคม": 5, "may": 5,
    "มิ.ย.": 6, "มิถุนายน": 6, "jun": 6,
    "ก.ค.": 7, "กรกฎาคม": 7, "jul": 7,
    "ส.ค.": 8, "สิงหาคม": 8, "aug": 8,
    "ก.ย.": 9, "กันยายน": 9, "sep": 9,
    "ต.ค.": 10, "ตุลาคม": 10, "oct": 10,
    "พ.ย.": 11, "พฤศจิกายน": 11, "nov": 11,
    "ธ.ค.": 12, "ธันวาคม": 12, "dec": 12,
}


def _parse_due_date_to_month(due_str: str) -> str | None:
    """Convert งวดจ่าย string like '15 พ.ค. 2568' to YYYY-MM (Gregorian)."""
    if not due_str:
        return None
    due_lower = due_str.lower().strip()
    for thai, month_num in THAI_MONTHS.items():
        if thai.lower() in due_lower:
            year_m = re.search(r"\b(\d{4})\b", due_str)
            if year_m:
                year = int(year_m.group(1))
                if year > 2400:   # Buddhist Era → Gregorian
                    year -= 543
                return f"{year}-{month_num:02d}"
    # Try plain DD/MM/YYYY or DD-MM-YYYY
    m = re.search(r"\d{1,2}[\/\-](\d{1,2})[\/\-](\d{2,4})", due_str)
    if m:
        month_num = int(m.group(1))
        year = int(m.group(2))
        if year < 100:
            year += 2000
        if year > 2400:
            year -= 543
        return f"{year}-{month_num:02d}"
    return None


# ------------------------------------------------------------------ #
# Page: Dashboard
# ------------------------------------------------------------------ #

def page_dashboard():
    st.header("Monthly Overview")

    card_names = db.get_card_names()
    if not card_names:
        st.info("No data yet. Upload a statement to get started.")
        return

    # Card filter
    filter_col, _ = st.columns([3, 4])
    with filter_col:
        selected_card = st.selectbox(
            "View",
            ["All Cards"] + card_names,
            key="dash_card",
        )

    card_arg = None if selected_card == "All Cards" else selected_card
    monthly = db.get_monthly_summary(card_name=card_arg)

    if not monthly:
        st.info("No data for this card yet.")
        return

    df_monthly = pd.DataFrame(monthly)
    months_available = df_monthly["statement_month"].tolist()

    with filter_col:
        selected_months = st.multiselect(
            "Months",
            options=months_available,
            default=months_available[-3:] if len(months_available) >= 3 else months_available,
            key="dash_months",
        )

    if not selected_months:
        selected_months = months_available

    df_filtered = df_monthly[df_monthly["statement_month"].isin(selected_months)]
    latest = df_filtered.iloc[-1] if not df_filtered.empty else None
    prev = df_filtered.iloc[-2] if len(df_filtered) > 1 else None

    # KPI cards
    k1, k2, k3, k4 = st.columns(4)
    if latest is not None:
        delta = float(latest["total"]) - float(prev["total"]) if prev is not None else None
        k1.metric(
            "Month Full Amount",
            f"฿{latest['total']:,.2f}",
            delta=f"฿{delta:+,.0f}" if delta is not None else None,
            delta_color="inverse",
        )
        k2.metric("Usage", f"฿{latest['usage_total']:,.2f}")
        k3.metric("Installation (ยอดชำระงวดนี้)", f"฿{latest['installation_total']:,.2f}")

    cat_summary = db.get_category_summary(months=selected_months, card_name=card_arg)
    if cat_summary:
        k4.metric("Top Category", cat_summary[0]["category"], f"฿{cat_summary[0]['total']:,.0f}")

    st.divider()

    # ---- Per-card stacked bar (only when "All Cards" selected) ----
    if selected_card == "All Cards" and len(card_names) > 1:
        st.subheader("Per-Card Monthly Spend")
        per_card = db.get_monthly_summary_per_card()
        df_pc = pd.DataFrame(per_card)
        df_pc = df_pc[df_pc["statement_month"].isin(selected_months)]

        fig_pc = go.Figure()
        for cname in card_names:
            sub = df_pc[df_pc["card_name"] == cname]
            fig_pc.add_bar(x=sub["statement_month"], y=sub["total"], name=cname)
        fig_pc.update_layout(
            barmode="group",
            xaxis_title="Month",
            yaxis_title="Amount (THB)",
            legend=dict(orientation="h", y=1.1),
            margin=dict(l=0, r=0, t=30, b=0),
            height=300,
        )
        st.plotly_chart(fig_pc, use_container_width=True)
        st.divider()

    # ---- Combined trend + category donut ----
    col_bar, col_pie = st.columns([3, 2])

    with col_bar:
        st.subheader("Usage vs Installation")
        fig_bar = go.Figure()
        fig_bar.add_bar(
            x=df_filtered["statement_month"],
            y=df_filtered["usage_total"],
            name="Usage",
            marker_color="#3B82F6",
        )
        fig_bar.add_bar(
            x=df_filtered["statement_month"],
            y=df_filtered["installation_total"],
            name="Installation",
            marker_color="#6B7280",
        )
        fig_bar.update_layout(
            barmode="stack",
            xaxis_title="Month",
            yaxis_title="Amount (THB)",
            legend=dict(orientation="h", y=1.1),
            margin=dict(l=0, r=0, t=30, b=0),
            height=320,
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    with col_pie:
        st.subheader("By Category")
        if cat_summary:
            df_cat = pd.DataFrame(cat_summary)
            colors = [CATEGORY_COLORS.get(c, "#94A3B8") for c in df_cat["category"]]
            fig_pie = go.Figure(
                go.Pie(
                    labels=df_cat["category"],
                    values=df_cat["total"],
                    hole=0.45,
                    marker_colors=colors,
                    textinfo="label+percent",
                    hovertemplate="%{label}: ฿%{value:,.2f}<extra></extra>",
                )
            )
            fig_pie.update_layout(
                showlegend=False,
                margin=dict(l=0, r=0, t=30, b=0),
                height=320,
            )
            st.plotly_chart(fig_pie, use_container_width=True)

    # Category table
    if cat_summary:
        st.subheader("Category Breakdown")
        df_ct = pd.DataFrame(cat_summary).rename(
            columns={"category": "Category", "total": "Total (THB)", "count": "Transactions"}
        )
        df_ct["Total (THB)"] = df_ct["Total (THB)"].map("฿{:,.2f}".format)
        st.dataframe(df_ct, use_container_width=True, hide_index=True)


# ------------------------------------------------------------------ #
# Page: Upload Statement
# ------------------------------------------------------------------ #

def page_upload():
    st.header("Upload Statement")

    col_file, col_card, col_month = st.columns([3, 1, 1])
    with col_file:
        uploaded = st.file_uploader("Credit card statement PDF", type=["pdf"])
    with col_card:
        existing_cards = db.get_card_names()
        card_input = st.text_input(
            "Card Nickname",
            value=existing_cards[0] if existing_cards else "",
            help="e.g. KrungsriVisa1, KrungsriPlat",
            placeholder="KrungsriVisa1",
        )
        if existing_cards:
            card_quick = st.selectbox(
                "Or pick existing",
                ["— new —"] + existing_cards,
                key="card_quick",
            )
            if card_quick != "— new —":
                card_input = card_quick
    with col_month:
        now = datetime.now()
        stmt_month = st.text_input(
            "Statement Month",
            value=f"{now.year}-{now.month:02d}",
            help="YYYY-MM format",
        )

    if not uploaded:
        st.info("Upload a PDF to continue.")
        return

    password = st.session_state.get("pdf_password", "")
    if not password:
        st.warning("Enter the PDF password in the sidebar first.")
    if not card_input.strip():
        st.warning("Enter a card nickname.")

    if st.button("Parse PDF", type="primary"):
        with st.spinner("Parsing PDF..."):
            parser = PDFParser(password=password or None)
            file_bytes = io.BytesIO(uploaded.read())
            result = parser.parse(file_bytes)

        if result.get("error"):
            st.error(f"Parse error: {result['error']}")
            with st.expander("Troubleshooting"):
                st.write("- Check the password is correct (current: hidden in sidebar)")
                st.write("- Default Krungsri PDF password format: DDMMMYYYY e.g. 16Sep2001")

        # Auto-suggest card name from filename
        auto_card = detect_card_from_filename(uploaded.name)
        if auto_card and not card_input.strip():
            card_input = auto_card

        # Auto-suggest statement month from งวดจ่าย (due date) in PDF
        due = result.get("summary", {}).get("due_date", "")
        auto_month = _parse_due_date_to_month(due)

        st.session_state["parse_result"] = result
        st.session_state["parse_filename"] = uploaded.name
        st.session_state["parse_month"] = auto_month or stmt_month
        st.session_state["parse_card"] = card_input.strip() or auto_card or "My Card"
        st.session_state["parse_auto_month"] = auto_month

    result = st.session_state.get("parse_result")
    if not result:
        return

    # Auto-detected month from งวดจ่าย
    auto_month = st.session_state.get("parse_auto_month")
    if auto_month:
        st.info(f"งวดจ่าย detected: **{auto_month}** — statement month pre-filled. Change above if wrong.")
    elif result.get("summary", {}).get("due_date"):
        st.warning(f"งวดจ่าย found ('{result['summary']['due_date']}') but could not parse to YYYY-MM. Please set Statement Month manually.")

    # Summary row from PDF header
    summary = result.get("summary", {})
    if any(summary.values()):
        sc1, sc2, sc3, sc4 = st.columns(4)
        if summary.get("due_date"):
            sc1.metric("งวดจ่าย (Due Date)", summary["due_date"])
        if summary.get("billing_cycle"):
            sc2.metric("รอบบัญชี", summary["billing_cycle"][:30])
        if summary.get("total_amount_due"):
            sc3.metric("Total Amount Due", f"฿{summary['total_amount_due']:,.2f}")
        if summary.get("minimum_payment"):
            sc4.metric("Minimum Payment", f"฿{summary['minimum_payment']:,.2f}")

    transactions = result.get("transactions", [])

    if not transactions:
        st.warning("No transactions extracted. The parser may need tuning for this PDF.")
        with st.expander("Raw extracted text — share this to help tune the parser"):
            st.text(result.get("raw_text", "")[:6000])
        return

    st.success(f"Found {len(transactions)} transactions")

    cat.load_from_db(db)
    cat.categorize_batch(transactions)

    df = pd.DataFrame(transactions)[["date", "description", "amount", "section", "category"]]
    df["amount"] = df["amount"].round(2)

    st.subheader("Review & Edit Categories")
    st.caption("Installation rows already show ยอดชำระงวดนี้ as amount. Adjust before saving.")

    edited = st.data_editor(
        df,
        column_config={
            "category": st.column_config.SelectboxColumn("Category", options=CATEGORIES, required=True),
            "section": st.column_config.SelectboxColumn("Section", options=["usage", "installation"], required=True),
            "amount": st.column_config.NumberColumn("Amount (THB)", format="฿%.2f"),
        },
        use_container_width=True,
        num_rows="dynamic",
        hide_index=True,
    )

    usage_total = edited[edited["section"] == "usage"]["amount"].sum()
    inst_total = edited[edited["section"] == "installation"]["amount"].sum()
    tc1, tc2, tc3 = st.columns(3)
    tc1.metric("Usage Total", f"฿{usage_total:,.2f}")
    tc2.metric("Installation Total (ยอดชำระงวดนี้)", f"฿{inst_total:,.2f}")
    tc3.metric("Month Full Amount", f"฿{usage_total + inst_total:,.2f}")

    if st.button("Save Statement", type="primary"):
        card = st.session_state.get("parse_card", card_input.strip()) or "My Card"
        month = st.session_state.get("parse_month", stmt_month)
        filename = st.session_state.get("parse_filename", "unknown.pdf")
        db.save_statement(filename, card, month, edited.to_dict("records"))
        st.success(f"Saved: {card} — {month}")
        st.session_state.pop("parse_result", None)
        st.balloons()

    with st.expander("Raw extracted text"):
        st.text(result.get("raw_text", "")[:8000])


# ------------------------------------------------------------------ #
# Page: Transactions
# ------------------------------------------------------------------ #

def page_transactions():
    st.header("Transactions")

    card_names = db.get_card_names()
    if not card_names:
        st.info("No data yet. Upload a statement first.")
        return

    fc1, fc2, fc3, fc4 = st.columns(4)
    sel_card = fc1.selectbox("Card", ["All"] + card_names)
    statements = db.get_statements()
    months = sorted({s["statement_month"] for s in statements}, reverse=True)
    sel_month = fc2.selectbox("Month", ["All"] + months)
    sel_cat = fc3.selectbox("Category", ["All"] + CATEGORIES)
    sel_section = fc4.selectbox("Section", ["All", "usage", "installation"])

    card_arg = None if sel_card == "All" else sel_card
    all_tx = db.get_transactions(card_name=card_arg)
    df = pd.DataFrame(all_tx)

    if df.empty:
        st.info("No transactions found.")
        return

    if sel_month != "All":
        df = df[df["statement_month"] == sel_month]
    if sel_cat != "All":
        df = df[df["category"] == sel_cat]
    if sel_section != "All":
        df = df[df["section"] == sel_section]

    st.caption(f"{len(df)} transactions | Total: ฿{df['amount'].sum():,.2f}")

    display_cols = ["card_name", "statement_month", "date", "description", "amount", "category", "section"]
    edited = st.data_editor(
        df[display_cols].rename(columns={"statement_month": "month", "card_name": "card"}),
        column_config={
            "category": st.column_config.SelectboxColumn("Category", options=CATEGORIES),
            "section": st.column_config.SelectboxColumn("Section", options=["usage", "installation"]),
            "amount": st.column_config.NumberColumn("Amount (THB)", format="฿%.2f"),
        },
        use_container_width=True,
        hide_index=True,
        disabled=["card", "month", "date", "description", "amount", "section"],
    )

    if st.button("Save Category Changes"):
        for i, row in edited.iterrows():
            if row["category"] != df.iloc[i]["category"]:
                db.update_transaction_category(int(df.iloc[i]["id"]), row["category"])
        st.success("Categories updated.")
        st.rerun()

    csv = df[display_cols].to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "Export CSV",
        data=csv,
        file_name=f"transactions_{sel_card}_{sel_month}.csv".replace("All", "all"),
        mime="text/csv",
    )


# ------------------------------------------------------------------ #
# Page: Settings
# ------------------------------------------------------------------ #

def page_settings():
    st.header("Settings")

    st.subheader("Category Keywords")
    st.caption("Matched case-insensitively against merchant/description. Installation section is always auto-assigned.")

    cat.load_from_db(db)
    kw_rows = db.get_category_keywords()

    if kw_rows:
        df_kw = pd.DataFrame(kw_rows)
        for category in CATEGORIES[:-2]:  # Installation and Other are auto-assigned
            with st.expander(category):
                subset = df_kw[df_kw["category"] == category]
                for _, row in subset.iterrows():
                    c1, c2 = st.columns([5, 1])
                    c1.write(row["keyword"])
                    if c2.button("X", key=f"del_{row['id']}"):
                        db.delete_keyword(int(row["id"]))
                        st.rerun()
                with st.form(key=f"add_{category}"):
                    new_kw = st.text_input("Add keyword", key=f"kw_{category}")
                    if st.form_submit_button("Add") and new_kw.strip():
                        db.add_keyword(category, new_kw.strip())
                        cat.load_from_db(db)
                        st.rerun()

    st.divider()
    st.subheader("Manage Statements")

    statements = db.get_statements()
    if statements:
        for s in statements:
            c1, c2, c3, c4 = st.columns([2, 2, 3, 1])
            c1.write(s["card_name"])
            c2.write(s["statement_month"])
            c3.write(f"฿{s['total_amount']:,.2f} ({s['filename']})")
            if c4.button("Delete", key=f"del_stmt_{s['id']}"):
                db.delete_statement(s["id"])
                st.rerun()
    else:
        st.info("No statements loaded.")

    st.divider()
    st.subheader("Hosting Guide")
    with st.expander("Deploy on Streamlit Community Cloud (free)"):
        st.markdown("""
1. Push this repo to GitHub.
2. Go to **share.streamlit.io** → sign in with GitHub → New app.
3. Select repo, set main file = `app.py`, click **Deploy**.

**Storage note:** Streamlit Cloud resets SQLite on restart. Use **Export CSV** after each session to back up data, or ask to add a Supabase persistent backend.
        """)


# ------------------------------------------------------------------ #
# Router
# ------------------------------------------------------------------ #

if page == "Dashboard":
    page_dashboard()
elif page == "Upload Statement":
    page_upload()
elif page == "Transactions":
    page_transactions()
elif page == "Settings":
    page_settings()
