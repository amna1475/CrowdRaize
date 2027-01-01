"""Limits and vocabulary of the marketplace (module.md sections 6 and 7)."""

from crowdraise.files.policy import JPEG, PNG

CURRENCY = "USD"

TITLE_MIN, TITLE_MAX = 5, 80
DESCRIPTION_MAX = 5_000
SAMPLES_MAX = 5
SAMPLE_TEXT_MAX = 5_000  # the spec caps the number of samples, not their length; same limit as a description

MAX_PRICE_MINOR = 1_000_000  # the minimum is the setting MKT_MIN_PRICE_MINOR
MIN_RUN_FEE_MINOR, MAX_RUN_FEE_MINOR = 10, 100_000

TOOLS = ("web_search", "content_generation", "social_post_draft", "email_draft")
PROMPT_MIN, PROMPT_MAX = 20, 8_000
RUN_TOKENS_MIN, RUN_TOKENS_MAX = 256, 8_000

REASON_MIN, REASON_MAX = 10, 2_000  # an Admin's reason to reject or suspend

PACKAGE_KIND = "agent_package"
IMAGE_KIND = "other"  # this kind also allows PDF, so the type is checked too
IMAGE_MIMES = (PNG, JPEG)
