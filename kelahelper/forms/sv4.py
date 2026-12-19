"""SV 4 (Claim: reimbursement for travel expenses). Applicant fields only.

Field names were read from the official SV4e.pdf (02.23) by matching widget positions to the
printed labels in section 1 and 2. The trip list, purpose and signature are left to the user.
"""
SV4_URL = "https://www.kela.fi/benefit-forms/SV4e.pdf"

SV4_MAPPING = {
    "TX 1000": "personal_id",  # Personal identity code
    "TX 1001": "kela_name",    # Family name and given name
    "TX 1002": "phone",        # Telephone
    "TX 1003": "email",        # E-mail
    "TX 1005": "iban",         # 2. Bank account number
}

SV4_LABELS = {
    "TX 1000": "Personal identity code",
    "TX 1001": "Family name and given name",
    "TX 1002": "Telephone",
    "TX 1003": "E-mail",
    "TX 1005": "Bank account number",
}
