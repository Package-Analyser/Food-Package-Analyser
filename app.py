from datetime import datetime
import hmac
import json
import time
import streamlit as st
from fpdf import FPDF
from fpdf.fonts import FontFace
from google import genai
from google.genai import errors, types
from PIL import Image

st.set_page_config(page_title="FSSAI Label Auditor", layout="centered")

# 1. Invite Access Code Gate (protects your API quota during private beta)
if not st.session_state.get("authenticated"):
    st.title("FSSAI Food Label Auditor (Private Beta)")
    st.write("Enter your pilot invite code to access the compliance auditor.")
    entered_code = st.text_input("Invite Access Code", type="password")

    if st.button("Unlock Auditor", type="primary"):
        expected_code = str(st.secrets.get("APP_PASSCODE", ""))
        if expected_code and hmac.compare_digest(entered_code, expected_code):
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Invalid invite code. Message us on LinkedIn for beta access.")
    st.stop()

# 2. Load Gemini API key securely from Streamlit Cloud Secrets
try:
    API_KEY = st.secrets["GEMINI_API_KEY"]
except Exception:
    API_KEY = ""

if not API_KEY:
    st.error("API Key missing. Add GEMINI_API_KEY in your Streamlit Cloud App Settings -> Secrets.")
    st.stop()

client = genai.Client(api_key=API_KEY)

# 3. Load your 25-rule FSSAI JSON rulebook
with open("fssai_rules.json", "r", encoding="utf-8") as file:
    ALL_RULES = json.load(file)

# Official FSSAI %RDA Adult Reference Values (Labelling & Display Reg 5(3)(b))
FSSAI_RDA_REF = {
    "energy_kcal": ("Energy (kcal)", 2000.0),
    "total_fat_g": ("Total Fat (g)", 67.0),
    "saturated_fat_g": ("Saturated Fat (g)", 22.0),
    "trans_fat_g": ("Trans Fat (g)", 2.0),
    "added_sugars_g": ("Added Sugars (g)", 50.0),
    "sodium_mg": ("Sodium (mg)", 2000.0),
}


def sanitize_pdf_text(text):
    """Cleans markdown symbols and special characters for standard PDF fonts."""
    replacements = {
        "₹": "Rs. ",
        "—": "-",
        "–": "-",
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "•": "-",
        "≥": ">=",
        "≤": "<=",
        "**": "",
        "`": "",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text.encode("latin-1", "replace").decode("latin-1")


def render_pdf_table(pdf, table_rows):
    """Draws a bordered, multi-column table with wrapped text inside each cell."""
    if not table_rows:
        return

    num_cols = len(table_rows[0])

    normalized_rows = []
    for row in table_rows:
        if len(row) > num_cols:
            row = row[: num_cols - 1] + [" | ".join(row[num_cols - 1 :])]
        elif len(row) < num_cols:
            row = row + [""] * (num_cols - len(row))
        normalized_rows.append(row)

    if num_cols == 4:
        col_widths = (48, 36, 20, 86)  # Rule ID | Category | Status | Findings
    elif num_cols == 3:
        col_widths = (48, 22, 120)     # Check | Status | Details
    else:
        col_widths = None

    pdf.ln(2)
    pdf.set_font("Helvetica", "", 8.5)
    header_style = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(30, 58, 95))

    with pdf.table(
        col_widths=col_widths,
        headings_style=header_style,
        borders_layout="ALL",
        line_height=5,
        padding=2,
        text_align="LEFT",
    ) as table:
        for row_data in normalized_rows:
            row = table.row()
            for cell_text in row_data:
                row.cell(cell_text)

    pdf.ln(4)


def create_pdf_report(product_name, audit_standard, math_markdown, audit_markdown):
    """Builds a clean, formatted PDF report with client SKU header and bordered tables."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    # Report Header
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "FSSAI Packaging & Nutrition Compliance Audit", new_x="LMARGIN", new_y="NEXT")

    if product_name and product_name.strip():
        pdf.set_font("Helvetica", "B", 11)
        sku_line = sanitize_pdf_text(f"Brand / Product SKU: {product_name.strip()}")
        pdf.cell(0, 7, sku_line, new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 10)
    generated_on = datetime.now().strftime("%d %b %Y, %I:%M %p")
    meta_line = sanitize_pdf_text(f"Standard: {audit_standard}  |  Generated: {generated_on}")
    pdf.cell(0, 6, meta_line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    full_content = (
        "## 1. Nutrition Table & %RDA Math Verification\n"
        + math_markdown
        + "\n\n## 2. Full FSSAI Packaging Audit Report\n"
        + audit_markdown
    )

    table_buffer = []

    for raw_line in full_content.splitlines():
        stripped = raw_line.strip()

        if stripped.startswith("|") and stripped.endswith("|"):
            if "---" in stripped:
                continue
            cells = [sanitize_pdf_text(c.strip()) for c in stripped.strip("|").split("|")]
            table_buffer.append(cells)
            continue

        if table_buffer:
            render_pdf_table(pdf, table_buffer)
            table_buffer = []

        line = sanitize_pdf_text(stripped)
        pdf.set_x(pdf.l_margin)

        if not line:
            pdf.ln(2.5)
            continue

        if line.startswith("### "):
            pdf.ln(2)
            pdf.set_font("Helvetica", "B", 11)
            pdf.multi_cell(0, 6, line.replace("### ", ""))
        elif line.startswith("## "):
            pdf.ln(4)
            pdf.set_font("Helvetica", "B", 13)
            pdf.multi_cell(0, 7, line.replace("## ", ""))
        elif line.startswith("# "):
            pdf.ln(4)
            pdf.set_font("Helvetica", "B", 14)
            pdf.multi_cell(0, 8, line.replace("# ", ""))
        else:
            if line.startswith("* "):
                line = "- " + line[2:]
            pdf.set_font("Helvetica", "", 10)
            pdf.multi_cell(0, 5.5, line)

    if table_buffer:
        render_pdf_table(pdf, table_buffer)

    return bytes(pdf.output())


def call_gemini_with_fallback(contents, as_json=False):
    """Calls Gemini and switches to a backup model if traffic spikes."""
    models_to_try = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
    config = types.GenerateContentConfig(response_mime_type="application/json") if as_json else None

    for model_name in models_to_try:
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config
            )
        except errors.ServerError:
            time.sleep(2)
            continue
        except Exception as e:
            st.error(f"API Error: {e}")
            return None
    return None


def verify_nutrition_math(data):
    """Runs deterministic Python math checks on extracted nutrition numbers."""
    findings = []
    per_100 = data.get("per_100") or {}
    per_serve = data.get("per_serve") or {}
    declared_rda = data.get("declared_rda_percent") or {}
    serve_size = data.get("serve_size_g_or_ml")

    # Check 1: Atwater Calorie Calculation (4-4-9 kcal/g rule) per 100g/100ml
    kcal = per_100.get("energy_kcal")
    prot = per_100.get("protein_g")
    carb = per_100.get("carbohydrate_g")
    fat = per_100.get("total_fat_g")

    if all(v is not None for v in [kcal, prot, carb, fat]):
        calc_kcal = round((prot * 4) + (carb * 4) + (fat * 9), 1)
        diff_pct = abs(calc_kcal - kcal) / max(kcal, 1) * 100
        if diff_pct <= 15:
            findings.append(f"| Calorie Math (4-4-9 Rule) | PASS | Declared **{kcal} kcal** vs. Calculated **{calc_kcal} kcal** (within tolerance) |")
        else:
            findings.append(f"| Calorie Math (4-4-9 Rule) | WARNING | Declared **{kcal} kcal** vs. Calculated **{calc_kcal} kcal** ({round(diff_pct, 1)}% gap - check dietary fiber/polyols) |")

    # Check 2: Sub-Nutrient Logic (Sugars <= Carbs, Sat+Trans Fat <= Total Fat)
    tot_sug = per_100.get("total_sugars_g")
    add_sug = per_100.get("added_sugars_g")
    sat_fat = per_100.get("saturated_fat_g")
    trans_fat = per_100.get("trans_fat_g")

    if tot_sug is not None and carb is not None and tot_sug > carb:
        findings.append(f"| Carbohydrate vs. Sugar | FAIL | Total Sugars (**{tot_sug}g**) cannot exceed Total Carbohydrate (**{carb}g**) |")
    if add_sug is not None and tot_sug is not None and add_sug > tot_sug:
        findings.append(f"| Total vs. Added Sugars | FAIL | Added Sugars (**{add_sug}g**) cannot exceed Total Sugars (**{tot_sug}g**) |")
    if all(v is not None for v in [sat_fat, trans_fat, fat]) and (sat_fat + trans_fat) > (fat + 0.2):
        findings.append(f"| Fat Breakdown Math | FAIL | Saturated + Trans Fat (**{round(sat_fat + trans_fat, 2)}g**) exceeds Total Fat (**{fat}g**) |")

    # Check 3: Per-Serve Scaling Check (if serve size is printed)
    if serve_size and kcal and per_serve.get("energy_kcal") is not None:
        expected_serve_kcal = round(kcal * (serve_size / 100.0), 1)
        actual_serve_kcal = per_serve.get("energy_kcal")
        if abs(expected_serve_kcal - actual_serve_kcal) > max(2.0, expected_serve_kcal * 0.05):
            findings.append(f"| Per-Serve Scaling ({serve_size}g/ml) | FAIL | Declared **{actual_serve_kcal} kcal** per serve, expected **~{expected_serve_kcal} kcal** |")

    # Check 4: %RDA Math Check against FSSAI 2,000 kcal Adult Reference
    for key, (label, ref_val) in FSSAI_RDA_REF.items():
        serve_val = per_serve.get(key)
        decl_val = declared_rda.get(key)

        if serve_val is not None:
            expected_rda = round((serve_val / ref_val) * 100, 1)
            if decl_val is None:
                findings.append(f"| %RDA: {label} | MISSING | Per-serve is **{serve_val}** (should be **{expected_rda}% RDA**), but %RDA is missing |")
            elif abs(expected_rda - decl_val) > 1.0:
                findings.append(f"| %RDA: {label} | FAIL | Printed **{decl_val}%**, but FSSAI formula (`{serve_val} / {ref_val}`) gives **{expected_rda}%** |")
            else:
                findings.append(f"| %RDA: {label} | PASS | Printed **{decl_val}%** matches calculated **{expected_rda}%** |")

    if not findings:
        return "Nutrition values were too blurry or incomplete in the photo to verify math automatically."

    table_header = "| Check | Status | Details |\n| :--- | :--- | :--- |\n"
    return table_header + "\n".join(findings)


# 4. Build the Web App UI with Two Tabs
st.title("FSSAI Food Label Auditor")

if "saved_audit" not in st.session_state:
    st.session_state.saved_audit = None

tab1, tab2 = st.tabs(["1. Photo Label & Math Audit", "2. Manual %RDA Calculator"])

# --- TAB 1: PHOTO AUDIT + AUTO MATH VERIFICATION + PDF DOWNLOAD ---
with tab1:
    st.write("Upload front and back photos of a packaged food label to check all FSSAI rules and verify nutrition table math.")

    product_name = st.text_input(
        "Brand & Product SKU Name (Optional — appears on the PDF report header):",
        placeholder="e.g., SpiceCraft Roasted Masala Makhana (50g)"
    )

    audit_mode = st.radio(
        "Select Regulatory Standard:",
        [
            "Current Rules (Active Today)",
            "Future-Ready Audit (Includes July 2027 Amendments)"
        ]
    )

    if "Current Rules" in audit_mode:
        active_rules = [r for r in ALL_RULES if r["status"] == "active"]
    else:
        active_rules = ALL_RULES

    st.caption(f"Loaded {len(active_rules)} regulatory checks from rulebook.")

    uploaded_files = st.file_uploader(
        "Upload front and back label photos (JPG or PNG)",
        type=["jpg", "jpeg", "png"],
        accept_multiple_files=True
    )

    if uploaded_files:
        images = [Image.open(file) for file in uploaded_files]
        cols = st.columns(len(images))
        for col, img in zip(cols, images):
            col.image(img, use_container_width=True)

        if st.button("Run Full Compliance & Math Audit"):
            with st.spinner("Step 1/2: Checking packaging against FSSAI rules..."):
                rules_text = json.dumps(active_rules, indent=2)
                audit_prompt = f"""
                You are an expert FSSAI compliance auditor. Inspect ALL uploaded photos of this food product together.
                Audit strictly against these rules:
                {rules_text}

                Return a structured report with:
                1. **Executive Summary:** Readiness score out of 10 and urgent risks.
                2. **Rule-by-Rule Audit Table:** Rule ID, Category, Status (PASS / FAIL / WARNING / NOT VISIBLE), and Findings.
                3. **Exact Designer Fixes:** Actionable edits needed before printing.
                If any text is blurry or missing across all images, mark it 'NOT VISIBLE'.
                """
                audit_response = call_gemini_with_fallback([audit_prompt] + images, as_json=False)

            with st.spinner("Step 2/2: Extracting nutrition table & verifying %RDA math..."):
                math_prompt = """
                Extract all numeric values from the Nutrition Information panel across these images.
                Return ONLY a JSON object with this exact structure (use null if a number is not visible):
                {
                  "serve_size_g_or_ml": null,
                  "per_100": {
                    "energy_kcal": null,
                    "protein_g": null,
                    "carbohydrate_g": null,
                    "total_sugars_g": null,
                    "added_sugars_g": null,
                    "total_fat_g": null,
                    "saturated_fat_g": null,
                    "trans_fat_g": null,
                    "sodium_mg": null
                  },
                  "per_serve": {
                    "energy_kcal": null,
                    "total_fat_g": null,
                    "saturated_fat_g": null,
                    "trans_fat_g": null,
                    "added_sugars_g": null,
                    "sodium_mg": null
                  },
                  "declared_rda_percent": {
                    "energy_kcal": null,
                    "total_fat_g": null,
                    "saturated_fat_g": null,
                    "trans_fat_g": null,
                    "added_sugars_g": null,
                    "sodium_mg": null
                  }
                }
                """
                math_response = call_gemini_with_fallback([math_prompt] + images, as_json=True)

            if audit_response:
                math_md = "Could not parse nutrition numbers from this image."
                if math_response:
                    try:
                        extracted_numbers = json.loads(math_response.text)
                        math_md = verify_nutrition_math(extracted_numbers)
                    except Exception:
                        pass

                pdf_bytes = create_pdf_report(product_name, audit_mode, math_md, audit_response.text)
                safe_slug = "".join(c if c.isalnum() else "_" for c in product_name).strip("_")
                file_prefix = f"FSSAI_Audit_{safe_slug}" if safe_slug else "FSSAI_Audit_Report"

                st.session_state.saved_audit = {
                    "math_md": math_md,
                    "audit_md": audit_response.text,
                    "pdf_bytes": pdf_bytes,
                    "filename": f"{file_prefix}_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf"
                }
            else:
                st.warning("AI servers are temporarily busy. Please wait 15 seconds and click Run again.")

    if st.session_state.saved_audit:
        report = st.session_state.saved_audit
        st.download_button(
            label="Download Full Audit Report (PDF)",
            data=report["pdf_bytes"],
            file_name=report["filename"],
            mime="application/pdf",
            type="primary"
        )

        st.subheader("1. Nutrition Table & %RDA Math Verification")
        st.markdown(report["math_md"])

        st.divider()
        st.subheader("2. Full FSSAI Packaging Audit Report")
        st.markdown(report["audit_md"])

# --- TAB 2: MANUAL CALCULATOR FOR PRE-PRINT LABELS ---
with tab2:
    st.write("Enter per-100g/ml values and serving size to calculate exact FSSAI %RDA numbers and verify calorie math.")

    col1, col2 = st.columns(2)
    with col1:
        serve_g = st.number_input("Serving Size (g or ml)", min_value=1.0, value=30.0, step=1.0)
        kcal_100 = st.number_input("Declared Energy per 100g/ml (kcal)", min_value=0.0, value=450.0)
        prot_100 = st.number_input("Protein per 100g/ml (g)", min_value=0.0, value=8.0)
        carb_100 = st.number_input("Total Carbohydrate per 100g/ml (g)", min_value=0.0, value=60.0)
        tot_sug_100 = st.number_input("Total Sugars per 100g/ml (g)", min_value=0.0, value=18.0)
    with col2:
        add_sug_100 = st.number_input("Added Sugars per 100g/ml (g)", min_value=0.0, value=15.0)
        fat_100 = st.number_input("Total Fat per 100g/ml (g)", min_value=0.0, value=20.0)
        sat_fat_100 = st.number_input("Saturated Fat per 100g/ml (g)", min_value=0.0, value=9.0)
        trans_fat_100 = st.number_input("Trans Fat per 100g/ml (g)", min_value=0.0, value=0.1)
        sod_100 = st.number_input("Sodium per 100g/ml (mg)", min_value=0.0, value=320.0)

    if st.button("Calculate & Verify Nutrition Table"):
        calc_kcal = round((prot_100 * 4) + (carb_100 * 4) + (fat_100 * 9), 1)
        st.markdown(f"**Calculated Atwater Energy (4-4-9):** `{calc_kcal} kcal` per 100g/ml (Declared: `{kcal_100} kcal`)")

        if tot_sug_100 > carb_100:
            st.error("Error: Total Sugars cannot exceed Total Carbohydrate.")
        if add_sug_100 > tot_sug_100:
            st.error("Error: Added Sugars cannot exceed Total Sugars.")
        if (sat_fat_100 + trans_fat_100) > (fat_100 + 0.1):
            st.error("Error: Saturated Fat + Trans Fat cannot exceed Total Fat.")

        scale = serve_g / 100.0
        rows = [
            ("Energy (kcal)", kcal_100, round(kcal_100 * scale, 1), round((kcal_100 * scale / 2000.0) * 100, 1)),
            ("Total Fat (g)", fat_100, round(fat_100 * scale, 2), round((fat_100 * scale / 67.0) * 100, 1)),
            ("Saturated Fat (g)", sat_fat_100, round(sat_fat_100 * scale, 2), round((sat_fat_100 * scale / 22.0) * 100, 1)),
            ("Trans Fat (g)", trans_fat_100, round(trans_fat_100 * scale, 2), round((trans_fat_100 * scale / 2.0) * 100, 1)),
            ("Added Sugars (g)", add_sug_100, round(add_sug_100 * scale, 2), round((add_sug_100 * scale / 50.0) * 100, 1)),
            ("Sodium (mg)", sod_100, round(sod_100 * scale, 1), round((sod_100 * scale / 2000.0) * 100, 1)),
        ]

        md_table = f"| Nutrient | Per 100g/ml | Per Serve ({serve_g}g/ml) | Official FSSAI %RDA |\n| :--- | :--- | :--- | :--- |\n"
        for name, p100, pserve, rda in rows:
            md_table += f"| {name} | {p100} | {pserve} | **{rda}%** |\n"

        st.subheader("FSSAI-Compliant %RDA Breakdown")
        st.markdown(md_table)
