"""HDFC alert parser tests. Every sample is a real alert body, lightly trimmed."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

import pytest

from vatapi.classify import Classifier
from vatapi.parsers import hdfc

EMAIL_DATE = datetime(2026, 7, 16, 5, 12, 44)

UPI_SWIGGY = (
    "Dear Customer, Greetings from HDFC Bank! Rs.195.00 is debited from your account "
    "ending 0000 towards VPA swiggy1online.gpay@okpayaxis (Swiggy Limited) on 16-07-26. "
    "UPI transaction reference no.: 367914795970. If you did not authorize..."
)

UPI_INSTAMART = (
    "Dear Customer, Greetings from HDFC Bank! Rs.769.00 is debited from your account "
    "ending 0000 towards VPA swiggyinstamartecom@axb (SWIGGY INSTAMART PRIVATE LIMITED) "
    "on 12-07-26. UPI transaction reference no.: 126141377234."
)

UPI_DINEOUT = (
    "Dear Customer, Greetings from HDFC Bank! Rs.20.00 is debited from your account "
    "ending 0000 towards VPA swiggydineout1online.gpay@okpayaxis (SWIGGY LIMITED) "
    "on 03-07-26. UPI transaction reference no.: 993644895399."
)

UPI_LOCAL_RESTAURANT = (
    "Dear Customer, Greetings from HDFC Bank! Rs.210.00 is debited from your account "
    "ending 0000 towards VPA 339325947184648@cnrb (The Madurai Kitchen) on 10-07-26. "
    "UPI transaction reference no.: 812345678901."
)

UPI_NON_FOOD = (
    "Dear Customer, Greetings from HDFC Bank! Rs.3689.00 is debited from your account "
    "ending 0000 towards VPA ikeaindiawlqr@icici (IKEA India Private Limited) on 14-07-26. "
    "UPI transaction reference no.: 401234567890."
)

# Legacy wording from alerts@hdfcbank.net, used until roughly Feb 2026.
# No parentheses around the merchant, different reference phrasing.
UPI_LEGACY_SWIGGY = (
    "Dear Customer, Rs.336.00 has been debited from account 0000 to VPA "
    "swiggystores@icici Swiggy on 31-12-25. Your UPI transaction reference "
    "number is 922127064762. If you did not authorize this transaction..."
)

UPI_LEGACY_ZOMATO = (
    "Dear Customer, Rs.667.33 has been debited from account 0000 to VPA "
    "zomato-order@ptybl ZOMATO LIMITED on 31-12-25. Your UPI transaction "
    "reference number is 116470578766."
)

UPI_LEGACY_MASKED_ACCOUNT = (
    "Dear Customer, Rs.2320.00 has been debited from account **0000 to VPA "
    "examplepayee@oksbi SAMPLE PAYEE NAME on 31-12-24. Your UPI transaction "
    "reference number is 705419938834."
)

UPI_TRANSFER = (
    "Dear Customer, Rs.45000.00 has been debited from account 0000 to account **3333 "
    "on 05-07-26.Your UPI transaction reference number is 618695855601. Please call..."
)

CARD_ZOMATO = (
    "Dear Customer, Greetings from HDFC Bank. We would like to inform you that Rs. 463.83 "
    "has been debited from your HDFC Bank Credit Card ending 1111 towards ZOMATO "
    "on 22 Jun, 2026 at 19:08:39. To check..."
)

CARD_ZOMATO_LIMITED = (
    "Dear Customer, Greetings from HDFC Bank. We would like to inform you that Rs. 311.58 "
    "has been debited from your HDFC Bank Credit Card ending 1111 towards ZOMATO LIMITED "
    "on 22 Jun, 2026 at 23:44:32. To check..."
)


def _parse(body: str):
    return hdfc.parse(body, email_id="test", email_date=EMAIL_DATE)


def test_upi_merchant_alert():
    txn = _parse(UPI_SWIGGY)
    assert txn is not None
    assert txn.amount == Decimal("195.00")
    assert txn.vpa == "swiggy1online.gpay@okpayaxis"
    assert txn.merchant_raw == "Swiggy Limited"
    assert txn.instrument == "upi"
    assert txn.account == "0000"
    assert txn.txn_date == date(2026, 7, 16)
    assert txn.ref == "367914795970"


def test_credit_card_alert():
    txn = _parse(CARD_ZOMATO)
    assert txn is not None
    assert txn.amount == Decimal("463.83")
    assert txn.merchant_raw == "ZOMATO"
    assert txn.instrument == "credit_card"
    assert txn.account == "1111"
    assert txn.txn_date == date(2026, 6, 22)
    assert txn.txn_time == time(19, 8, 39)


def test_card_ref_is_stable_and_unique():
    """Card alerts carry no reference number, so one is synthesised."""
    a, b = _parse(CARD_ZOMATO), _parse(CARD_ZOMATO_LIMITED)
    assert a.ref != b.ref
    assert _parse(CARD_ZOMATO).ref == a.ref  # deterministic across runs


def test_legacy_upi_wording_without_parentheses():
    """Regression: this shape covers everything before ~Feb 2026.

    Not handling it silently dropped more than a year of history, which read
    as "the data doesn't go back further" rather than as a parser gap.
    """
    txn = _parse(UPI_LEGACY_SWIGGY)
    assert txn is not None
    assert txn.amount == Decimal("336.00")
    assert txn.vpa == "swiggystores@icici"
    assert txn.merchant_raw == "Swiggy"
    assert txn.txn_date == date(2025, 12, 31)
    assert txn.ref == "922127064762"


def test_legacy_wording_keeps_multi_word_merchants():
    txn = _parse(UPI_LEGACY_ZOMATO)
    assert txn.merchant_raw == "ZOMATO LIMITED"
    assert txn.amount == Decimal("667.33")

    txn = _parse(UPI_LEGACY_MASKED_ACCOUNT)
    assert txn.merchant_raw == "SAMPLE PAYEE NAME"
    assert txn.account == "0000", "leading asterisks should be stripped"
    assert txn.txn_date == date(2024, 12, 31)


def test_legacy_platform_vpas_still_classify(classifier):
    assert classifier.classify(_parse(UPI_LEGACY_SWIGGY)).platform == "swiggy"
    assert classifier.classify(_parse(UPI_LEGACY_ZOMATO)).platform == "zomato"


CARD_LEGACY = (
    "Dear Card Member, Thank you for using your HDFC Bank Credit Card ending 1111 "
    "for Rs 363.00 at AMAZON on 29-01-2025 10:49:20. Authorization code:- 036945 "
    "After the above transaction, the available limit is..."
)

ATM_WITHDRAWAL = (
    "Dear Card Holder, Thank you for using your HDFC Bank Debit Card ending 2222 for "
    "ATM withdrawal for Rs 1000.00 in CHENNAI at VALMIKI NAGAR CHENNAI on "
    "29-04-2025 09:42:03. After the above transaction..."
)


def test_legacy_credit_card_wording():
    txn = _parse(CARD_LEGACY)
    assert txn is not None
    assert txn.amount == Decimal("363.00")
    assert txn.merchant_raw == "AMAZON"
    assert txn.instrument == "credit_card"
    assert txn.txn_date == date(2025, 1, 29)
    assert txn.txn_time == time(10, 49, 20)


def test_atm_withdrawal_is_not_parsed_as_a_merchant():
    """Near-identical wording, but 'VALMIKI NAGAR CHENNAI' is a location."""
    assert _parse(ATM_WITHDRAWAL) is None


CARD_IS_DEBITED = (
    "Dear Customer, Greetings from HDFC Bank! Rs.318.00 is debited from your HDFC Bank "
    "Credit Card ending 1111 towards Swiggy Limited on 04 Oct, 2025 at 21:34:28. "
    "To know your available balance, outstanding amount..."
)

DEBIT_CARD_PURCHASE = (
    "Dear Customer, Greetings from HDFC Bank! Rs.1000.00 is debited from your HDFC Bank "
    "Debit Card ending 2222 at MS COFFEE IDEAS on 10 Oct, 2025 at 17:09:21. "
    "For more details on this transaction, please..."
)

REVERSAL = (
    "Dear Customer, Greetings from HDFC Bank! Transaction reversal of Rs.2.00 has been "
    "initiated to your HDFC Bank Credit Card ending 1111. From Merchant:A UBER INDIA "
    "SYSTE PVT L Date Time: 23 Sep, 2025 at 05:12:43"
)

CREDIT_REFUND = (
    "Dear Customer, Rs. 561.00 is successfully credited to your account **0000 by VPA "
    "upiswiggy@icici SWIGGY on 03-10-25. Your UPI transaction reference number is "
    "527614592452. Thank you for banking with us"
)


def test_is_debited_card_wording(classifier):
    txn = _parse(CARD_IS_DEBITED)
    assert txn is not None
    assert txn.amount == Decimal("318.00")
    assert txn.merchant_raw == "Swiggy Limited"
    assert classifier.classify(txn).platform == "swiggy"


def test_debit_card_purchase_is_captured():
    """'at <merchant>' rather than 'towards <merchant>', and a debit card."""
    txn = _parse(DEBIT_CARD_PURCHASE)
    assert txn is not None
    assert txn.amount == Decimal("1000.00")
    assert txn.merchant_raw == "MS COFFEE IDEAS"


def test_reversals_and_credits_are_not_spend():
    """Money moving the other way would otherwise inflate every total."""
    assert _parse(REVERSAL) is None
    assert _parse(CREDIT_REFUND) is None


def test_account_transfer_is_not_spend():
    txn = _parse(UPI_TRANSFER)
    assert txn is not None
    assert txn.amount == Decimal("45000.00")
    assert txn.category == "transfer"
    assert txn.platform == "transfer"


def test_unrecognised_body_returns_none():
    assert _parse("Your HDFC credit card statement is ready to view.") is None


def test_truncated_body_without_reference_still_parses():
    """The reference number sits at the very end and is often cut off.

    Losing the transaction over a missing reference would silently understate
    spend, so a deterministic synthetic reference is used instead.
    """
    truncated = UPI_SWIGGY.split("UPI transaction reference")[0]
    txn = _parse(truncated)
    assert txn is not None
    assert txn.amount == Decimal("195.00")
    assert txn.vpa == "swiggy1online.gpay@okpayaxis"
    assert txn.ref == _parse(truncated).ref  # stable across runs
    assert "367914795970" not in txn.ref


def test_synthetic_refs_distinguish_same_day_merchants():
    a = _parse(UPI_SWIGGY.split("UPI transaction reference")[0])
    b = _parse(
        UPI_SWIGGY.replace("Rs.195.00", "Rs.276.00").split("UPI transaction reference")[0]
    )
    assert a.ref != b.ref


def test_html_body_is_handled():
    html = f"<html><body><p>{UPI_SWIGGY}</p></body></html>"
    txn = hdfc.parse(html, "test", EMAIL_DATE)
    assert txn is not None and txn.amount == Decimal("195.00")


# --- classification ---------------------------------------------------------


@pytest.fixture(scope="module")
def classifier():
    return Classifier()


@pytest.mark.parametrize(
    "body,platform,category",
    [
        (UPI_SWIGGY, "swiggy", "delivery"),
        (UPI_INSTAMART, "swiggy_instamart", "quick_commerce"),
        (UPI_DINEOUT, "swiggy_dineout", "dine_out"),
        (CARD_ZOMATO, "zomato", "delivery"),
        (CARD_ZOMATO_LIMITED, "zomato", "delivery"),
    ],
)
def test_platform_classification(classifier, body, platform, category):
    txn = classifier.classify(_parse(body))
    assert txn.platform == platform
    assert txn.category == category


def test_instamart_beats_generic_swiggy_rule(classifier):
    """Instamart VPAs also contain 'swiggy'; rule order must disambiguate."""
    txn = classifier.classify(_parse(UPI_INSTAMART))
    assert txn.platform == "swiggy_instamart"


def test_direct_restaurant_keyword_match(classifier):
    txn = classifier.classify(_parse(UPI_LOCAL_RESTAURANT))
    assert txn.category == "direct_restaurant"
    assert txn.platform is None


def test_non_food_is_excluded(classifier):
    txn = classifier.classify(_parse(UPI_NON_FOOD))
    assert txn.category == "non_food"


def test_unknown_merchant_stays_unclassified(classifier):
    body = UPI_LOCAL_RESTAURANT.replace("The Madurai Kitchen", "SAMPLE UNKNOWN PAYEE")
    txn = classifier.classify(_parse(body))
    assert txn.category == "unclassified", "unknown payees must not be guessed into food"
