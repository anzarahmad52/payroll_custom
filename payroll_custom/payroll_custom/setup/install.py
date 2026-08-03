import json
from pathlib import Path

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD = {
    "fieldname": "custom_vacation_days_per_year",
    "label": "Vacation Days Per Year",
    "fieldtype": "Float",
    "insert_after": "payroll_cost_center",
    "description": "Annual vacation entitlement used by employee-wise Vacation Accrual formulas.",
}

EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD = {
    "fieldname": "custom_gosi_category",
    "label": "GOSI Category",
    "fieldtype": "Select",
    "insert_after": "custom_vacation_days_per_year",
    "description": "Employee-maintained GOSI category used to match Employer GOSI accrual rules.",
    "options": "Saudi Existing System\nSaudi New System\nNon Saudi",
}

LEGACY_EMPLOYEE_GOSI_CATEGORY_FIELDNAME = "custom_" + "employer_gosi_category"
LEGACY_EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD_NAME = "Employee-" + LEGACY_EMPLOYEE_GOSI_CATEGORY_FIELDNAME
VALID_EMPLOYEE_GOSI_CATEGORY_VALUES = {
    "Saudi Existing System",
    "Saudi New System",
    "Non Saudi",
}

DEFAULT_ACCRUAL_FORMULAS_FILE = Path(__file__).with_name("default_accrual_formulas.json")
ACCRUAL_FORMULA_SCHEMA_FILE = (
    Path(__file__).resolve().parents[1] / "doctype" / "accrual_formula" / "accrual_formula.json"
)


def _raise_setup_validation_error(message):
    frappe.throw(f"Accrual Formula defaults setup error: {message}")


def setup_accrual_defaults():
    ensure_employee_accrual_custom_fields()
    ensure_default_accrual_formulas()


def ensure_employee_accrual_custom_fields():
    custom_fields = [
        EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD,
        EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD,
    ]

    create_custom_fields({"Employee": custom_fields}, update=True)
    migrate_legacy_employee_gosi_category_values()
    delete_legacy_employee_gosi_category_custom_field()
    clear_employee_custom_field_cache()


def migrate_legacy_employee_gosi_category_values():
    if not frappe.db.exists("Custom Field", LEGACY_EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD_NAME):
        return

    legacy_rows = frappe.db.sql(
        """
        SELECT name, {0}, custom_gosi_category
        FROM `tabEmployee`
        WHERE COALESCE({0}, '') <> ''
        """.format(LEGACY_EMPLOYEE_GOSI_CATEGORY_FIELDNAME),
        as_dict=True,
    )

    if not legacy_rows:
        return

    migrated_count = 0
    invalid_rows = []

    for row in legacy_rows:
        legacy_value = (getattr(row, LEGACY_EMPLOYEE_GOSI_CATEGORY_FIELDNAME) or "").strip()
        if legacy_value not in VALID_EMPLOYEE_GOSI_CATEGORY_VALUES:
            invalid_rows.append({"employee": row.name, "value": legacy_value})
            continue

        if (row.custom_gosi_category or "").strip():
            continue

        frappe.db.set_value(
            "Employee",
            row.name,
            "custom_gosi_category",
            legacy_value,
            update_modified=False,
        )
        migrated_count += 1

    if invalid_rows:
        frappe.throw(
            _(
                "Found invalid legacy {0} values for some Employee rows. Please correct them before rerunning setup."
            ).format(LEGACY_EMPLOYEE_GOSI_CATEGORY_FIELDNAME)
        )


def delete_legacy_employee_gosi_category_custom_field():
    if not frappe.db.exists("Custom Field", LEGACY_EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD_NAME):
        return

    frappe.delete_doc(
        "Custom Field",
        LEGACY_EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD_NAME,
        force=True,
        ignore_permissions=True,
    )


def clear_employee_custom_field_cache():
    frappe.clear_cache(doctype="Employee")
    frappe.clear_cache(doctype="Custom Field")


def ensure_default_accrual_formulas():
    for formula in load_default_accrual_formula_definitions():
        ensure_accrual_formula(formula)


def ensure_accrual_formula(formula):
    formula_name_field = get_accrual_formula_name_field()
    formula_name = formula.get(formula_name_field)

    if frappe.db.exists("Accrual Formula", {formula_name_field: formula_name}):
        return

    doc = frappe.get_doc({
        "doctype": "Accrual Formula",
        **formula,
    })
    doc.insert(ignore_permissions=True)


def get_accrual_formula_name_field():
    schema = load_accrual_formula_schema()

    for field in schema.get("fields", []) or []:
        if field.get("fieldname") == "formula_name" and field.get("unique"):
            return "formula_name"

    _raise_setup_validation_error("Accrual Formula schema must define unique field 'formula_name'.")


def get_accrual_formula_required_fields():
    schema = load_accrual_formula_schema()

    required_fields = []
    for field in schema.get("fields", []) or []:
        if field.get("reqd"):
            required_fields.append(field.get("fieldname"))

    return [fieldname for fieldname in required_fields if fieldname]


def load_accrual_formula_schema():
    try:
        raw = ACCRUAL_FORMULA_SCHEMA_FILE.read_text(encoding="utf-8")
        schema = json.loads(raw)
    except json.JSONDecodeError as exc:
        _raise_setup_validation_error(f"unable to parse Accrual Formula schema JSON: {exc}")
    except OSError as exc:
        _raise_setup_validation_error(f"unable to read Accrual Formula schema file: {exc}")

    if not isinstance(schema, dict):
        _raise_setup_validation_error("Accrual Formula schema root must be an object.")

    return schema


def load_default_accrual_formula_definitions():
    try:
        raw = DEFAULT_ACCRUAL_FORMULAS_FILE.read_text(encoding="utf-8")
        definitions = json.loads(raw)
    except json.JSONDecodeError as exc:
        _raise_setup_validation_error(f"unable to parse default Accrual Formula JSON: {exc}")
    except OSError as exc:
        _raise_setup_validation_error(f"unable to read default Accrual Formula file: {exc}")

    if not isinstance(definitions, list):
        _raise_setup_validation_error("default Accrual Formula JSON root must be a list.")

    required_fields = get_accrual_formula_required_fields()
    formula_name_field = get_accrual_formula_name_field()

    validated_definitions = []
    for idx, definition in enumerate(definitions, start=1):
        if not isinstance(definition, dict):
            _raise_setup_validation_error(
                f"default formula entry at index {idx} must be an object."
            )

        missing_fields = [
            fieldname
            for fieldname in required_fields
            if definition.get(fieldname) in (None, "")
        ]
        if missing_fields:
            _raise_setup_validation_error(
                f"default formula entry at index {idx} is missing required fields: {', '.join(missing_fields)}"
            )

        if definition.get(formula_name_field) in (None, ""):
            _raise_setup_validation_error(
                f"default formula entry at index {idx} is missing logical identifier '{formula_name_field}'."
            )

        validated_definitions.append(definition)

    return validated_definitions
