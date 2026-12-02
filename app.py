import csv
import io
import hmac
import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st

# ---------------------------------------------------------------- config
GROUPS = ["Floor", "Bar", "Kitchen"]  # change here to rename / add groups
STAFF_COLS = ["name", "group", "point"]

ROTA_TO_GROUP = {
    "restaurant manager": "Floor",
    "table waiting": "Floor",
    "bar": "Bar",
    "kitchen": "Kitchen",
}

st.set_page_config(page_title="Tips splitter", page_icon="💷", layout="wide")


# ---------------------------------------------------------------- helpers
def split_groups(value):
    if isinstance(value, (list, tuple)):
        return [g for g in value if g]
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    return [g.strip() for g in str(value).split(",") if g.strip()]


def clean_staff(df):
    df = df.copy()
    for c in STAFF_COLS:
        if c not in df.columns:
            df[c] = None
    df = df[STAFF_COLS]
    df["name"] = df["name"].fillna("").astype(str).str.strip()
    df = df[df["name"] != ""]
    df["group"] = df["group"].apply(split_groups)
    df["point"] = pd.to_numeric(df["point"], errors="coerce").fillna(0.0)
    return df.reset_index(drop=True)


def read_staff_file(file):
    if file.name.lower().endswith(".csv"):
        df = pd.read_csv(file)
    else:
        df = pd.read_excel(file)
    df.columns = [str(c).strip().lower() for c in df.columns]
    if "name" not in df.columns:
        raise ValueError("The file needs a 'name' column (plus 'group' and 'point').")
    return clean_staff(df)


def staff_to_excel(df):
    out = df.copy()
    out["group"] = out["group"].apply(lambda g: ", ".join(split_groups(g)))
    buf = io.BytesIO()
    out.to_excel(buf, index=False)
    return buf.getvalue()


# ---------------------------------------------------------------- page 1
def page_staff():
    st.title("Staff, groups and points")
    st.caption("Drop an Excel file with columns name, group, point. Groups can be comma separated, e.g. 'Floor, Bar'.")

    if "staff" not in st.session_state:
        st.session_state.staff = pd.DataFrame(columns=STAFF_COLS)

    file = st.file_uploader("Staff file", type=["xlsx", "xls", "csv"])
    if file is not None and st.session_state.get("staff_file_id") != file.file_id:
        try:
            st.session_state.staff = read_staff_file(file)
            st.session_state.staff_file_id = file.file_id
            st.session_state.pop("staff_editor", None)  # rebuild the table from the new file
        except Exception as e:
            st.error(f"Could not read the file: {e}")

    # Re-base the editor on the latest edits whenever the widget is freshly created
    # (first visit, new file, or coming back from another page).
    if "staff_editor" not in st.session_state:
        st.session_state.staff_base = st.session_state.staff.copy()

    multiselect = getattr(st.column_config, "MultiselectColumn", None)
    if multiselect:
        group_col = multiselect("Group", options=GROUPS, help="Pick one or more groups")
    else:
        group_col = st.column_config.TextColumn(
            "Group", help=f"Comma separated, from: {', '.join(GROUPS)} (upgrade Streamlit for a dropdown)"
        )

    st.subheader("Staff table")
    edited = st.data_editor(
        st.session_state.staff_base,
        key="staff_editor",
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "name": st.column_config.TextColumn("Name", required=True),
            "group": group_col,
            "point": st.column_config.NumberColumn("Point", min_value=0.0, step=0.25, format="%.2f"),
        },
    )
    st.session_state.staff = clean_staff(edited)

    unknown = {g for gs in st.session_state.staff["group"] for g in gs} - set(GROUPS)
    if unknown:
        st.warning("Groups not in the group list (will be ignored in the calculation): " + ", ".join(sorted(unknown)))

    if not st.session_state.staff.empty:
        st.download_button(
            "Download edited table (Excel)",
            staff_to_excel(st.session_state.staff),
            "staff.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


# ---------------------------------------------------------------- page 2
def page_inputs():
    st.title("Percentages and daily tips")

    today = date.today()
    st.session_state.setdefault("range", (today - timedelta(days=6), today))
    st.session_state.setdefault("pct", {"Floor": 60.0, "Bar": 15.0,  "Kitchen": 25.0})
    st.session_state.setdefault("tips", {})

    with st.sidebar:
        picked = st.date_input("Date range", value=st.session_state.range)
    if not (isinstance(picked, (list, tuple)) and len(picked) == 2):
        st.info("Select an end date in the sidebar.")
        return
    start, end = picked
    st.session_state.range = (start, end)

    # --- section 1: percentages
    st.subheader("1. Share of the pot per group (%)")
    cols = st.columns(len(GROUPS))
    for col, g in zip(cols, GROUPS):
        st.session_state.pct[g] = col.number_input(
            g, min_value=0.0, max_value=100.0, step=1.0, value=float(st.session_state.pct[g])
        )
    total = sum(st.session_state.pct.values())
    if abs(total - 100) < 0.01:
        st.success("Total: 100%")
    else:
        st.warning(f"Total: {total:g}% (should be 100%)")

    # --- section 2: tips per day
    st.subheader("2. Tips per day (£)")
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    ekey = f"tips_editor_{start}_{end}"
    if ekey not in st.session_state:
        st.session_state.tips_base = pd.DataFrame(
            {"Date": days, "Tips (£)": [float(st.session_state.tips.get(d, 0.0)) for d in days]}
        )
    edited = st.data_editor(
        st.session_state.tips_base,
        key=ekey,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Date": st.column_config.DateColumn("Date", format="ddd DD MMM YYYY", disabled=True),
            "Tips (£)": st.column_config.NumberColumn("Tips (£)", min_value=0.0, step=1.0, format="£%.2f"),
        },
    )
    for d, v in zip(days, edited["Tips (£)"]):
        st.session_state.tips[d] = 0.0 if pd.isna(v) else float(v)
    st.metric("Total tips in range", f"£{sum(st.session_state.tips[d] for d in days):,.2f}")


# ---------------------------------------------------------------- page 3
def norm(s):
    """Normalise names so 'Stefano D Arpino' and 'Stefano D'Arpino' match."""
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def parse_date(x):
    """Parse dd/mm/yyyy text, or ISO yyyy-mm-dd (what Excel date cells turn into)."""
    s = str(x).strip()
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}", s):
        d = pd.to_datetime(s[:10], format="%Y-%m-%d", errors="coerce")
    elif re.match(r"^\d{1,2}/\d{1,2}/\d{4}", s):
        d = pd.to_datetime(s[:10].rstrip(" "), format="%d/%m/%Y", errors="coerce")
    elif re.match(r"^\d{1,2}/\d{1,2}/\d{2}\b", s):
        d = pd.to_datetime(s[:8], format="%d/%m/%y", errors="coerce")
    else:
        d = pd.to_datetime(s, dayfirst=True, errors="coerce")
    return None if pd.isna(d) else d.date()


def to_hours(x):
    s = str(x).strip()
    if not s:
        return 0.0
    try:
        if ":" in s:
            parts = s.split(":")
            return float(parts[0]) + float(parts[1]) / 60
        return float(s)
    except ValueError:
        return 0.0


def read_rota(file):
    if file.name.lower().endswith((".xlsx", ".xls")):
        raw = pd.read_excel(file, header=None, dtype=str).fillna("")
    else:
        text = file.getvalue().decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
        width = max(len(r) for r in rows)
        raw = pd.DataFrame([r + [""] * (width - len(r)) for r in rows])

    header_idx = None
    for i in range(len(raw)):
        if any(str(c).strip().lower() == "employee name" for c in raw.iloc[i]):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Could not find a row with an 'Employee Name' column.")

    # optional From / To rows above the header
    period = {}
    for i in range(header_idx):
        label = str(raw.iloc[i, 0]).strip().lower()
        if label in ("from", "to"):
            period[label] = parse_date(raw.iloc[i, 1])

    df = raw.iloc[header_idx + 1 :].copy()
    df.columns = [str(c).strip() for c in raw.iloc[header_idx]]
    cl = {c.lower(): c for c in df.columns}
    for needed in ("employee name", "date of shift", "recorded hours"):
        if needed not in cl:
            raise ValueError(f"Missing column '{needed}'.")

    def col(name):
        return df[cl[name]].astype(str).str.strip() if name in cl else ""

    out = pd.DataFrame(
        {
            "Ignore": False,
            "Employee Name": col("employee name"),
            "Date": df[cl["date of shift"]].apply(parse_date),
            "Rota": col("rota"),
            "Recorded": col("recorded"),
            "Recorded Hours": df[cl["recorded hours"]].apply(to_hours),
            "Status": col("status"),
        }
    )
    out = out[out["Employee Name"] != ""].reset_index(drop=True)
    return out, (period.get("from"), period.get("to"))


def page_calc():
    st.title("Tips calculator")

    if "staff" not in st.session_state or st.session_state.staff.empty:
        st.warning("Fill in the staff table on page 1 first.")
        return
    if "tips" not in st.session_state or "range" not in st.session_state:
        st.warning("Set the date range, percentages and tips on page 2 first.")
        return

    pct = st.session_state.pct
    if abs(sum(pct.values()) - 100) > 0.01:
        st.error("Group percentages on page 2 must add up to 100%.")
        return

    start, end = st.session_state.range
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    tips = {d: st.session_state.tips.get(d, 0.0) for d in days}

    # ---- rota upload + editable table
    file = st.file_uploader("Weekly rota export (Excel or CSV)", type=["xlsx", "xls", "csv"])
    if file is not None and st.session_state.get("rota_file_id") != file.file_id:
        try:
            st.session_state.rota, st.session_state.rota_period = read_rota(file)
            st.session_state.rota_file_id = file.file_id
            st.session_state.pop("rota_editor", None)
        except Exception as e:
            st.error(f"Could not read the file: {e}")

    if "rota" not in st.session_state:
        return

    p_from, p_to = st.session_state.get("rota_period", (None, None))
    if p_from and p_to and (p_from, p_to) != (start, end):
        st.info(
            f"The rota covers {p_from:%d/%m/%Y} to {p_to:%d/%m/%Y} but the date range on page 2 is "
            f"{start:%d/%m/%Y} to {end:%d/%m/%Y}. Only days inside the page 2 range are paid out."
        )

    if "rota_editor" not in st.session_state:
        st.session_state.rota_base = st.session_state.rota.copy()

    st.subheader("Rota (Recorded Hours are used; tick Ignore to exclude a row)")
    edited = st.data_editor(
        st.session_state.rota_base,
        key="rota_editor",
        num_rows="dynamic",
        use_container_width=True,
        height=400,
        column_config={
            "Ignore": st.column_config.CheckboxColumn("Ignore", default=False),
            "Employee Name": st.column_config.TextColumn("Employee Name", required=True),
            "Date": st.column_config.DateColumn("Date", format="DD/MM/YYYY"),
            "Recorded Hours": st.column_config.NumberColumn("Recorded Hours", min_value=0.0, step=0.01, format="%.2f"),
        },
    )
    st.session_state.rota = edited

    rota = edited.copy()
    rota["Ignore"] = rota["Ignore"].fillna(False).astype(bool)
    rota["Date"] = pd.to_datetime(rota["Date"], errors="coerce").dt.date
    rota["Recorded Hours"] = pd.to_numeric(rota["Recorded Hours"], errors="coerce").fillna(0.0)
    rota["key"] = rota["Employee Name"].fillna("").apply(norm)
    rota["group"] = rota["Rota"].fillna("").astype(str).str.strip().str.lower().map(ROTA_TO_GROUP)

    valid = (rota["key"] != "") & rota["Date"].notna() & (rota["Recorded Hours"] > 0)
    in_range = rota["Date"].isin(days)
    used = rota[valid & ~rota["Ignore"] & in_range]
    unmapped = sorted({r.strip() or "(blank)" for r in used.loc[used["group"].isna(), "Rota"].fillna("").astype(str)})
    if unmapped:
        st.warning("Shifts with a Rota value that has no tip group (ignored): " + ", ".join(unmapped))
    used = used[used["group"].notna()]
    
    
    st.caption(
        f"{len(used)} rows used, {int(rota['Ignore'].sum())} ignored, "
        f"{int((valid & ~rota['Ignore'] & ~in_range).sum())} outside the date range."
    )
    hours = {}
    for (d, g, key), h in used.groupby(["Date", "group", "key"])["Recorded Hours"].sum().items():
        hours.setdefault((d, g), {})[key] = h

    # ---- staff
    staff = st.session_state.staff.copy()
    staff["key"] = staff["name"].apply(norm)
    staff = staff.drop_duplicates("key").set_index("key")

    unmatched = sorted(set(used["Employee Name"][~used["key"].isin(staff.index)]))
    if unmatched:
        st.warning("In the rota but not in the staff table (ignored): " + ", ".join(unmatched))

    # ---- calculation
    records, unallocated = [], []
    for d in days:
        amount = tips[d]
        if amount <= 0:
            continue
        # weight of each person in each group: points x hours (hours split across their groups)
        weights = {g: {} for g in GROUPS}
        for key in staff.index:
            h = hours.get((key, d), 0.0)
            grps = [g for g in staff.loc[key, "group"] if g in weights]
            if h <= 0 or not grps:
                continue
            for g in grps:
                weights[g][key] = staff.loc[key, "point"] * h / len(grps)
        for g in GROUPS:
            pool = amount * pct[g] / 100
            tot = sum(weights[g].values())
            if pool <= 0:
                continue
            if tot <= 0:
                unallocated.append({"Date": d, "Group": g, "Unallocated (£)": round(pool, 2)})
                continue
            for key, w in weights[g].items():
                records.append({"Date": d, "name": staff.loc[key, "name"], "Group": g, "amount": pool * w / tot})

    st.divider()
    if unallocated:
        st.warning("Some group pools had nobody working (or zero points), so they were not paid out:")
        st.dataframe(pd.DataFrame(unallocated), hide_index=True)

    if not records:
        st.info("Nothing to split yet.")
        return

    res = pd.DataFrame(records)
    per_day = res.pivot_table(index="name", columns="Date", values="amount", aggfunc="sum", fill_value=0.0)
    per_day["Total"] = per_day.sum(axis=1)
    per_day = per_day.sort_values("Total", ascending=False)
    per_day.loc["TOTAL"] = per_day.sum()
    per_day = per_day.round(2)

    st.subheader("Total per person")
    st.dataframe(per_day[["Total"]].style.format("£{:.2f}"), use_container_width=True)
    st.subheader("Per person per day")
    st.dataframe(per_day.style.format("£{:.2f}"), use_container_width=True)
    st.download_button("Download CSV", per_day.to_csv().encode(), "tips_split.csv", "text/csv")


# ---------------------------------------------------------------- login
def check_login(username, password):
    try:
        stored = st.secrets["users"].get(username)
    except Exception:
        return False
    return stored is not None and hmac.compare_digest(str(stored).encode(), password.encode())


def login_gate():
    if st.session_state.get("authenticated"):
        with st.sidebar:
            if st.button("Log out"):
                st.session_state.clear()
                st.rerun()
        return
    st.title("Tips splitter")
    with st.form("login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in")
    if submitted:
        if check_login(username.strip(), password):
            st.session_state.authenticated = True
            st.rerun()
        st.error("Incorrect username or password.")
    st.stop()


# ---------------------------------------------------------------- navigation
login_gate()
pg = st.navigation(
    [
        st.Page(page_staff, title="1. Staff", icon="👥", default=True),
        st.Page(page_inputs, title="2. Tips input", icon="💷"),
        st.Page(page_calc, title="3. Calculator", icon="🧮"),
    ]
)
pg.run()
