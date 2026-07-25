import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from pathlib import Path
import json


EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD = {
    "fieldname": "custom_vacation_days_per_year",
    "label": "Vacation Days Per Year",
    "fieldtype": "Float",
    "insert_after": "payroll_cost_center",
    "description": "Annual vacation entitlement used by employee-wise Vacation Accrual formulas.",
}

DEFAULT_ACCRUAL_FORMULAS_FILE = Path(__file__).with_name("default_accrual_formulas.json")
ACCRUAL_FORMULA_SCHEMA_FILE = (
    Path(__file__).resolve().parents[1] / "doctype" / "accrual_formula" / "accrual_formula.json"
)


def _raise_setup_validation_error(message):
    frappe.throw(f"Accrual Formula defaults setup error: {message}")


def setup_accrual_defaults():
    ensure_employee_vacation_days_custom_field()
    ensure_vacation_accrual_formulas()


def ensure_employee_vacation_days_custom_field():
    if frappe.db.exists("Custom Field", f"Employee-{EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD['fieldname']}"):
        return

    create_custom_fields({"Employee": [EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD]}, update=False)


def ensure_vacation_accrual_formulas():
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
