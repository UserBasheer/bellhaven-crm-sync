"""Central settings. Everything secret comes from environment variables."""
import os

BASE_URL = os.environ.get(
    "BH_BASE_URL", "https://analyst-assessment-production.up.railway.app"
).rstrip("/")
CRM_API = f"{BASE_URL}/api/v1"
CRM_TOKEN = os.environ.get("CRM_TOKEN", "")

# The Bellhaven parent account in the CRM. Looked up by name at runtime if blank.
BELLHAVEN_PARENT_NAME = "Bellhaven Senior Living (Parent Account)"

DB_PATH = os.environ.get("BH_DB_PATH", "state.db")

# Website care offering -> CRM care_type picklist value
CARE_MAP = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Independent Living": "Independent Living",
}
