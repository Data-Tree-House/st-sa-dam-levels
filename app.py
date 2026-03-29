# ~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~
#
# Author: Johandielangman
#
# ~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~^~


import datetime
import os
import time
from urllib.parse import quote

import folium
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pymongo
import pymongo.synchronous
import pymongo.synchronous.collection
import streamlit as st
from dotenv import load_dotenv
from streamlit_folium import st_folium

from utils.umami import load_umami

load_dotenv()
load_umami()

# =========== // CONSTANTS // ===========

start_time = time.time()
LOCAL: bool = False

PALETTE = ["#e60000", "#ffaa02", "#fffe03", "#4de600", "#0959df"]

CHART_LAYOUT = {
    "plot_bgcolor": "#121212",
    "paper_bgcolor": "#2a2a2a",
    "font": {"color": "#ffffff", "family": "Poppins", "size": 12},
    "colorway": [
        "#ffc862",
        "#2d46b9",
        "#b49bc8",
        "#F36441",
        "#4de600",
        "#e60000",
    ],
    "margin": {"t": 36, "b": 40, "l": 50, "r": 20},
    "legend": {
        "orientation": "h",
        "yanchor": "bottom",
        "y": 1.02,
        "xanchor": "right",
        "x": 1,
        "bgcolor": "rgba(0,0,0,0)",
    },
}
AXIS_STYLE = {
    "gridcolor": "#3a3a3a",
    "linecolor": "#696969",
    "zerolinecolor": "#3a3a3a",
}

BAND_COLORS = {
    "Critical (<25%)": "#e60000",
    "Low (25-50%)": "#ffaa02",
    "Moderate (50-75%)": "#fffe03",
    "Good (75-90%)": "#4de600",
    "Full (90%+)": "#0959df",
}
BAND_ORDER = list(BAND_COLORS.keys())

TABLE_COLUMNS = {
    "dam": "Dam Name",
    "province": "Province",
    "river": "River",
    "full_storage_capacity": "FSC (M m³)",
    "this_week": "Current %",
    "last_year": "Last Year %",
    "wall_height_m": "Wall Height (m)",
    "year_completed": "Year Built",
    "nearest_locale": "Nearest Town",
}

st.set_page_config(
    page_title="Dam Dash",
    page_icon="💧",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.logo(
    "static/streamlit.png",
    icon_image="static/datatreehouse.circle.png",
    size="large",
    link="https://datatreehouse.org",
)

if not LOCAL:
    st.markdown(
        """<style>#MainMenu{visibility:hidden;}.stAppDeployButton{display:none;}footer{visibility:hidden;}</style>""",
        unsafe_allow_html=True,
    )


# =========== // HELPERS // ===========


def get_color(v: float) -> str:
    if v < 25:
        return PALETTE[0]
    if v < 50:
        return PALETTE[1]
    if v < 75:
        return PALETTE[2]
    if v < 90:
        return PALETTE[3]
    return PALETTE[4]


def theme(
    fig: go.Figure,
    height: int = 420,
) -> go.Figure:
    fig.update_layout(height=height, **CHART_LAYOUT)
    fig.update_xaxes(**AXIS_STYLE)
    fig.update_yaxes(**AXIS_STYLE)
    return fig


def range_selector():
    return {
        "buttons": [
            {"count": 1, "label": "1M", "step": "month", "stepmode": "backward"},
            {"count": 3, "label": "3M", "step": "month", "stepmode": "backward"},
            {"count": 6, "label": "6M", "step": "month", "stepmode": "backward"},
            {"count": 1, "label": "1Y", "step": "year", "stepmode": "backward"},
            {"step": "all", "label": "All"},
        ]
    }


def coffee_footer():
    st.markdown(
        "[![Buy us a coffee](./app/static/buy-us-a-coffee.png)](https://pos.snapscan.io/qr/Ew6rBAsV)",
        width=200,
    )


# =========== // MONGO // ===========


@st.cache_resource(ttl="30s")
def init_connection() -> pymongo.MongoClient:
    return pymongo.MongoClient(
        f"mongodb+srv://{quote(os.environ['MONGO_USERNAME'], safe='')}"
        f":{quote(os.environ['MONGO_PASSWORD'], safe='')}@{os.environ['MONGO_CLUSTER']}"
    )


client: pymongo.MongoClient = init_connection()
DB = client["dam-dash"]

# =========== // DATA // ===========


def get_latest_report_date():
    doc = DB["reports"].find_one(
        sort=[("report_date", -1)],
        projection={"report_date": 1},
    )
    return doc["report_date"] if doc else None


@st.cache_data(ttl="600s")
def get_filter_options():
    dates = sorted(
        DB["reports"].distinct("report_date"),
        reverse=True,
    )
    provs = sorted(DB["reports"].distinct("province"))
    return dates, provs


@st.cache_data(ttl="20s")
def get_data(report_date, province) -> pd.DataFrame:
    q = {}
    if report_date != "All":
        q["report_date"] = report_date
    if province != "All":
        q["province"] = province
    proj = dict.fromkeys(TABLE_COLUMNS.keys(), 1)
    proj.update({"lat_long": 1, "_id": 0})
    df = pd.DataFrame(DB["reports"].find(filter=q, projection=proj))
    df.rename(columns=TABLE_COLUMNS, inplace=True)
    df[TABLE_COLUMNS["full_storage_capacity"]] = (
        pd.to_numeric(df[TABLE_COLUMNS["full_storage_capacity"]], errors="coerce") / 1e6
    )
    return df


@st.cache_data(ttl="60s")
def compute_changes(report_date, province) -> pd.DataFrame:
    if report_date == "All":
        return pd.DataFrame()
    q = {"report_date": report_date}
    if province != "All":
        q["province"] = province
    current = list(DB["reports"].find(filter=q, projection={"dam": 1, "this_week": 1, "_id": 0}))
    if not current:
        return pd.DataFrame()
    dam_names = [d["dam"] for d in current]
    current_map = {d["dam"]: d["this_week"] for d in current}
    pipeline = [
        {"$match": {"dam": {"$in": dam_names}, "report_date": {"$lt": report_date}}},
        {"$sort": {"dam": 1, "report_date": -1}},
        {"$group": {"_id": "$dam", "prev": {"$first": "$this_week"}}},
    ]
    prev_map = {d["_id"]: d["prev"] for d in DB["reports"].aggregate(pipeline)}
    rows = []
    for dam in dam_names:
        cur = current_map[dam]
        prev = prev_map.get(dam)
        rows.append({"dam": dam, "current": cur, "change": round(cur - prev, 1) if prev is not None else None})
    return pd.DataFrame(rows)


@st.cache_data(ttl="60s")
def get_province_snapshot(report_date) -> pd.DataFrame:
    q = {} if report_date == "All" else {"report_date": report_date}
    items = list(
        DB["reports"].find(filter=q, projection={"province": 1, "this_week": 1, "full_storage_capacity": 1, "_id": 0})
    )
    if not items:
        return pd.DataFrame()
    df = pd.DataFrame(items)
    df["full_storage_capacity"] = pd.to_numeric(df["full_storage_capacity"], errors="coerce")
    df["this_week"] = pd.to_numeric(df["this_week"], errors="coerce")
    df.dropna(subset=["full_storage_capacity", "this_week"], inplace=True)
    df["weighted"] = df["this_week"] * df["full_storage_capacity"]
    s = (
        df.groupby("province")
        .agg(
            dam_count=("this_week", "count"),
            weighted_sum=("weighted", "sum"),
            total_cap=("full_storage_capacity", "sum"),
            simple_avg=("this_week", "mean"),
        )
        .reset_index()
    )
    s["capacity_weighted_avg"] = (s["weighted_sum"] / s["total_cap"]).round(1)
    s["simple_avg"] = s["simple_avg"].round(1)
    s["total_capacity_Mm3"] = (s["total_cap"] / 1e6).round(1)
    s.sort_values("capacity_weighted_avg", ascending=False, inplace=True)

    def band(x):
        if x < 25:
            return "Critical (<25%)"
        if x < 50:
            return "Low (25-50%)"
        if x < 75:
            return "Moderate (50-75%)"
        if x < 90:
            return "Good (75-90%)"
        return "Full (90%+)"

    df["band"] = df["this_week"].apply(band)
    bc = (
        df.groupby(["province", "band"])
        .size()
        .reset_index(name="n")
        .pivot(index="province", columns="band", values="n")
        .fillna(0)
        .astype(int)
        .reset_index()
    )
    return s.merge(bc, on="province", how="left")


@st.cache_data(ttl="300s")
def get_all_dams():
    return sorted(DB["reports"].distinct("dam"))


@st.cache_data(ttl="300s")
def get_all_provinces():
    return sorted(DB["reports"].distinct("province"))


@st.cache_data(ttl="300s")
def get_db_date_range():
    mn = DB["reports"].find_one(sort=[("report_date", 1)])["report_date"]
    mx = DB["reports"].find_one(sort=[("report_date", -1)])["report_date"]
    return mn, mx


@st.cache_data(ttl="300s")
def get_hist_dam(dam_names, start, end) -> pd.DataFrame:
    items = list(
        DB["reports"].find(
            filter={
                "dam": {"$in": dam_names},
                "report_date": {"$gte": start, "$lte": end},
            },
            projection={
                "dam": 1,
                "report_date": 1,
                "this_week": 1,
                "province": 1,
                "river": 1,
                "_id": 0,
            },
        )
    )
    df = pd.DataFrame(items)
    if not df.empty:
        df["report_date"] = pd.to_datetime(df["report_date"])
        df.sort_values(["dam", "report_date"], inplace=True)
    return df


@st.cache_data(ttl="300s")
def get_hist_province(prov_names, start, end) -> pd.DataFrame:
    items = list(
        DB["reports"].find(
            filter={
                "province": {"$in": prov_names},
                "report_date": {"$gte": start, "$lte": end},
            },
            projection={
                "province": 1,
                "report_date": 1,
                "this_week": 1,
                "full_storage_capacity": 1,
                "_id": 0,
            },
        )
    )
    df = pd.DataFrame(items)
    if df.empty:
        return df
    df["report_date"] = pd.to_datetime(df["report_date"])
    df["full_storage_capacity"] = pd.to_numeric(df["full_storage_capacity"], errors="coerce")
    df["this_week"] = pd.to_numeric(df["this_week"], errors="coerce")
    df.dropna(subset=["full_storage_capacity", "this_week"], inplace=True)
    df["weighted"] = df["this_week"] * df["full_storage_capacity"]
    agg = (
        df.groupby(["province", "report_date"])
        .agg(
            weighted_sum=("weighted", "sum"),
            total_cap=("full_storage_capacity", "sum"),
            dam_count=("this_week", "count"),
        )
        .reset_index()
    )
    agg["capacity_weighted_avg"] = (agg["weighted_sum"] / agg["total_cap"]).round(1)
    agg.sort_values(["province", "report_date"], inplace=True)
    return agg


# =========== // PAGE HEADER // ===========

st.title("South Africa Dam Levels")

report_dates, provinces = get_filter_options()
col_date, col_prov, col_metric = st.columns([2, 2, 1])

with col_date:
    report_date = st.selectbox(
        "Report Date", options=["All"] + report_dates, index=1 if get_latest_report_date() in report_dates else 0
    )
with col_prov:
    province = st.selectbox("Province", options=["All"] + provinces)
with col_metric:
    display_date = pd.to_datetime(report_date).strftime("%d %b %Y") if report_date != "All" else "All Dates"
    st.metric("Selected Date", display_date)

with st.spinner("Fetching data..."):
    data = get_data(report_date=report_date, province=province)

st.caption(f"{len(data)} dams" if report_date != "All" else f"{len(data)} dam reports across all dates")

# Metrics: biggest movers
if not data.empty and report_date != "All":
    changes_df = compute_changes(report_date, province)
    if not changes_df.empty:
        valid = changes_df.dropna(subset=["change"])
        if not valid.empty:
            top = valid.loc[valid["change"].idxmax()]
            bot = valid.loc[valid["change"].idxmin()]
            c1, c2 = st.columns(2)
            with c1:
                st.metric("Biggest Increase", top["dam"], delta=f"{top['change']:+.1f}%")
            with c2:
                st.metric("Biggest Decrease", bot["dam"], delta=f"{bot['change']:+.1f}%")


# =========== // TABS // ===========

tab_data, tab_map, tab_prov, tab_trends, tab_about = st.tabs(["Data", "Map", "Provinces", "Trends", "About"])


# ─── DATA ───
with tab_data:
    data_display = data.copy()
    data_display.sort_values(
        by=[TABLE_COLUMNS["province"], TABLE_COLUMNS["this_week"]], ascending=[True, False], inplace=True
    )

    if report_date != "All":
        changes_df = compute_changes(report_date, province)
        if not changes_df.empty:
            changes_df["Weekly Change"] = changes_df["change"].apply(
                lambda x: (f"+{x:.1f}%" if x > 0 else f"{x:.1f}%") if x is not None else "—"
            )
            data_display = data_display.merge(
                changes_df[["dam", "Weekly Change"]], left_on=TABLE_COLUMNS["dam"], right_on="dam", how="left"
            ).drop(columns=["dam"], errors="ignore")

    main_cols = [TABLE_COLUMNS["dam"], TABLE_COLUMNS["province"], TABLE_COLUMNS["river"], TABLE_COLUMNS["this_week"]]
    if "Weekly Change" in data_display.columns:
        main_cols.append("Weekly Change")
    main_cols.append(TABLE_COLUMNS["full_storage_capacity"])
    st.dataframe(data_display[main_cols], hide_index=True, use_container_width=True)

    detail_cols = [
        c
        for c in [
            TABLE_COLUMNS["dam"],
            TABLE_COLUMNS["last_year"],
            TABLE_COLUMNS["wall_height_m"],
            TABLE_COLUMNS["year_completed"],
            TABLE_COLUMNS["nearest_locale"],
        ]
        if c in data_display.columns
    ]
    if detail_cols:
        with st.expander("Additional Details"):
            st.dataframe(data_display[detail_cols], hide_index=True, use_container_width=True)

    col_dl, _ = st.columns([1, 3])
    with col_dl:
        st.download_button(
            "Download CSV",
            data=data_display.to_csv(index=False),
            file_name=f"dam_data_{display_date.replace(' ', '_')}.csv",
            mime="text/csv",
        )
    coffee_footer()


# ─── MAP ───
with tab_map:
    if report_date == "All":
        st.info("Select a specific date to view the map.")
    else:
        min_fsc = data[TABLE_COLUMNS["full_storage_capacity"]].min()
        max_fsc = data[TABLE_COLUMNS["full_storage_capacity"]].max()

        def marker_size(fsc):
            return 6 + 9 * ((fsc - min_fsc) / (max_fsc - min_fsc) if max_fsc > min_fsc else 0)

        m = folium.Map(location=[-28, 24], zoom_start=6, tiles="OpenStreetMap")
        m.fit_bounds([[-35, 16.5], [-22, 33]])
        missing = 0
        for _, row in data.iterrows():
            ll = row["lat_long"]
            if not isinstance(ll, list) or len(ll) != 2 or not all(ll):
                missing += 1
                continue
            folium.CircleMarker(
                location=ll,
                radius=marker_size(row[TABLE_COLUMNS["full_storage_capacity"]]),
                color=get_color(row[TABLE_COLUMNS["this_week"]]),
                fill=True,
                fill_color=get_color(row[TABLE_COLUMNS["this_week"]]),
                fill_opacity=0.8,
                popup=f"<b>{row[TABLE_COLUMNS['dam']]}</b><br>Current: {row[TABLE_COLUMNS['this_week']]}%<br>River: {row[TABLE_COLUMNS['river']]}",
            ).add_to(m)

        st_folium(m, height=500, use_container_width=True, zoom=5, returned_objects=[])

        leg_col, note_col = st.columns([4, 1])
        with leg_col:
            st.markdown(
                " &nbsp;|&nbsp; ".join(
                    f"<span style='color:{c};'>■ {l}</span>"
                    for l, c in zip(["<25%", "25–50%", "50–75%", "75–90%", "90%+"], PALETTE)
                ),
                unsafe_allow_html=True,
            )
        with note_col:
            if missing:
                st.caption(f"{missing} dams missing coords")

    coffee_footer()


# ─── PROVINCES ───
with tab_prov:
    if report_date == "All":
        st.info("Select a specific date for province analysis.")
    else:
        ps = get_province_snapshot(report_date)
        if ps.empty:
            st.warning("No province data available.")
        else:
            best = ps.iloc[0]
            worst = ps.iloc[-1]
            nat = (
                (ps["capacity_weighted_avg"] * ps["total_cap"]).sum() / ps["total_cap"].sum()
                if "total_cap" in ps.columns
                else (ps["capacity_weighted_avg"] * ps["total_capacity_Mm3"]).sum() / ps["total_capacity_Mm3"].sum()
            )

            c1, c2, c3, c4 = st.columns(4)
            with c1:
                st.metric("Best Province", best["province"], delta=f"{best['capacity_weighted_avg']:.1f}%")
            with c2:
                st.metric("Worst Province", worst["province"], delta=f"{worst['capacity_weighted_avg']:.1f}%")
            with c3:
                st.metric("National Avg", f"{nat:.1f}%")
            with c4:
                st.metric("Total Capacity (M m³)", f"{ps['total_capacity_Mm3'].sum():,.0f}")

            ch1, ch2 = st.columns(2)

            with ch1:
                fig_bar = go.Figure(
                    go.Bar(
                        x=ps["province"],
                        y=ps["capacity_weighted_avg"],
                        marker_color=[get_color(v) for v in ps["capacity_weighted_avg"]],
                        text=ps["capacity_weighted_avg"].astype(str) + "%",
                        textposition="outside",
                        textfont=dict(color="#ffffff"),
                    )
                )
                fig_bar.update_layout(
                    title="Weighted Fill % by Province", xaxis_title=None, yaxis=dict(range=[0, 115], title="Fill %")
                )
                fig_bar.add_hline(y=50, line_dash="dot", line_color="#696969", line_width=1)
                theme(fig_bar)
                st.plotly_chart(fig_bar, use_container_width=True)

            with ch2:
                fig_stack = go.Figure()
                for band in BAND_ORDER:
                    if band in ps.columns:
                        fig_stack.add_trace(
                            go.Bar(name=band, x=ps["province"], y=ps[band], marker_color=BAND_COLORS[band])
                        )
                fig_stack.update_layout(
                    barmode="stack", title="Dam Count by Level Band", xaxis_title=None, yaxis_title="Dams"
                )
                theme(fig_stack)
                st.plotly_chart(fig_stack, use_container_width=True)

            tbl_cols = {
                "province": "Province",
                "dam_count": "Dams",
                "capacity_weighted_avg": "Weighted Avg %",
                "simple_avg": "Simple Avg %",
                "total_capacity_Mm3": "Capacity (M m³)",
            }
            st.dataframe(
                ps[[c for c in tbl_cols if c in ps.columns]].rename(columns=tbl_cols),
                hide_index=True,
                use_container_width=True,
            )

    coffee_footer()


# ─── TRENDS ───
with tab_trends:
    db_min, db_max = get_db_date_range()

    view_col, spacer = st.columns([2, 3])
    with view_col:
        view_mode = st.radio("View by", ["Individual Dams", "Province Comparison"], horizontal=True)

    col_s, col_e = st.columns(2)
    with col_s:
        hist_start = st.date_input(
            "Start Date",
            value=db_max - datetime.timedelta(days=180),
            min_value=db_min.date(),
            max_value=db_max.date(),
            key="hs",
        )
    with col_e:
        hist_end = st.date_input(
            "End Date", value=db_max.date(), min_value=db_min.date(), max_value=db_max.date(), key="he"
        )

    if hist_start > hist_end:
        st.error("Start date must be before end date.")
        st.stop()

    s_dt = datetime.datetime.combine(hist_start, datetime.time.min)
    e_dt = datetime.datetime.combine(hist_end, datetime.time.max)

    # ── Individual Dams ──
    if view_mode == "Individual Dams":
        selected_dams = st.multiselect("Select dams to compare", options=get_all_dams(), default=[], key="ds")

        if not selected_dams:
            st.info("Select at least one dam above.")
        else:
            with st.spinner("Loading..."):
                hd = get_hist_dam(selected_dams, s_dt, e_dt)

            if hd.empty:
                st.warning("No data found.")
            else:
                fig = px.line(
                    hd,
                    x="report_date",
                    y="this_week",
                    color="dam",
                    labels={"report_date": "Date", "this_week": "Fill %", "dam": "Dam"},
                    hover_data=["province", "river"],
                )
                fig.update_layout(xaxis_title=None, yaxis_title="Fill %", hovermode="x unified")
                fig.update_xaxes(rangeselector=range_selector(), type="date")
                for lvl, col in [(25, "#e60000"), (50, "#ffaa02"), (75, "#4de600")]:
                    fig.add_hline(
                        y=lvl,
                        line_dash="dot",
                        line_color=col,
                        line_width=1,
                        annotation_text=f"{lvl}%",
                        annotation_font_color=col,
                    )
                theme(fig, 480)
                st.plotly_chart(fig, use_container_width=True)

                stats = []
                for dam in selected_dams:
                    s = hd[hd["dam"] == dam]["this_week"]
                    if not s.empty:
                        stats.append(
                            {
                                "Dam": dam,
                                "Province": hd[hd["dam"] == dam]["province"].iloc[0],
                                "Min %": round(s.min(), 1),
                                "Max %": round(s.max(), 1),
                                "Avg %": round(s.mean(), 1),
                                "Current %": round(s.iloc[-1], 1),
                                "Std Dev": round(s.std(), 1),
                                "Reports": len(s),
                            }
                        )
                st.dataframe(pd.DataFrame(stats), use_container_width=True, hide_index=True)

    # ── Province Comparison ──
    else:
        selected_provs = st.multiselect(
            "Select provinces to compare", options=get_all_provinces(), default=[], key="ps"
        )

        if not selected_provs:
            st.info("Select at least one province above.")
        else:
            with st.spinner("Loading..."):
                ph = get_hist_province(selected_provs, s_dt, e_dt)

            if ph.empty:
                st.warning("No data found.")
            else:
                fig_p = px.line(
                    ph,
                    x="report_date",
                    y="capacity_weighted_avg",
                    color="province",
                    labels={"report_date": "Date", "capacity_weighted_avg": "Weighted Fill %", "province": "Province"},
                    custom_data=["dam_count"],
                )
                fig_p.update_traces(
                    hovertemplate="<b>%{fullData.name}</b><br>%{x|%d %b %Y}<br>%{y:.1f}%<br>%{customdata[0]} dams<extra></extra>"
                )
                fig_p.update_layout(xaxis_title=None, yaxis_title="Weighted Fill %", hovermode="x unified")
                fig_p.update_xaxes(rangeselector=range_selector(), type="date")
                fig_p.add_hline(y=50, line_dash="dot", line_color="#696969", line_width=1)
                theme(fig_p, 480)
                st.plotly_chart(fig_p, use_container_width=True)

                latest_dt = ph["report_date"].max()
                snap = ph[ph["report_date"] == latest_dt].sort_values("capacity_weighted_avg")

                snap_col, stat_col = st.columns([3, 2])

                with snap_col:
                    fig_s = go.Figure(
                        go.Bar(
                            x=snap["capacity_weighted_avg"],
                            y=snap["province"],
                            orientation="h",
                            marker_color=[get_color(v) for v in snap["capacity_weighted_avg"]],
                            text=snap["capacity_weighted_avg"].astype(str) + "%",
                            textposition="outside",
                            textfont=dict(color="#ffffff"),
                        )
                    )
                    fig_s.update_layout(
                        title=f"Snapshot — {latest_dt.strftime('%d %b %Y')}",
                        xaxis=dict(range=[0, 115], title="Fill %"),
                        yaxis_title=None,
                    )
                    fig_s.add_vline(x=50, line_dash="dot", line_color="#696969", line_width=1)
                    theme(fig_s, max(250, len(selected_provs) * 55))
                    st.plotly_chart(fig_s, use_container_width=True)

                with stat_col:
                    pstats = []
                    for prov in selected_provs:
                        p = ph[ph["province"] == prov]["capacity_weighted_avg"]
                        if not p.empty:
                            pstats.append(
                                {
                                    "Province": prov,
                                    "Min %": round(p.min(), 1),
                                    "Max %": round(p.max(), 1),
                                    "Avg %": round(p.mean(), 1),
                                    "Current %": round(p.iloc[-1], 1),
                                }
                            )
                    st.caption("Capacity-weighted summary")
                    st.dataframe(pd.DataFrame(pstats), use_container_width=True, hide_index=True)

    coffee_footer()


# ─── ABOUT ───
with tab_about:
    col_l, col_r = st.columns(2)

    with col_l:
        st.subheader("About")
        st.markdown("""
**South African Dam Dashboard** — weekly dam level updates sourced from the
[Department of Water and Sanitation](https://www.dws.gov.za/hydrology/Weekly/Province.aspx).

**Data** — sortable table with current levels, week-on-week change, and storage capacity.

**Map** — colour-coded markers sized proportionally to storage capacity.

**Provinces** — capacity-weighted average fill per province and dam counts by level band.

**Trends** — multi-dam or multi-province time-series with zoom controls.
""")

    with col_r:
        st.subheader("Notes")
        st.markdown("""
Weekly change is calculated by comparing the two most recent database records per dam,
not the stored `last_week` field which can be stale.

Capacity-weighted averages account for dam size: a 1 000 M m³ dam contributes ten times
more to the average than a 100 M m³ dam.

FSC = Full Storage Capacity in million cubic metres.
""")

    coffee_footer()


# =========== // PERFORMANCE // ===========

if time.time() - start_time > 10.0:
    msg = st.toast("Hang tight!", icon="⏳")
    time.sleep(3)
    msg.toast("Thanks for your patience!", icon="🎉")
