"""Plain language messages for the license screens, in English and Arabic."""

from __future__ import annotations

from typing import Optional

from .i18n import tr
from .licensing import (SUPPORT_EMAIL, SUPPORT_PHONE, Edition, LicenseResult, LicenseSnapshot, LicenseStatus,
                        TrialStatus)


def contact_details() -> str:
    """Where customers reach the developer. The phone line appears once SUPPORT_PHONE is filled in."""
    lines = [tr("Contact the developer to buy a license:"), tr("Email") + ": " + SUPPORT_EMAIL]
    if SUPPORT_PHONE.strip():
        lines.append(tr("Phone or WhatsApp") + ": " + SUPPORT_PHONE)
    return "\n".join(lines)


def edition_text(snapshot: LicenseSnapshot) -> str:
    """Says which edition is active and how many trial days remain."""
    saved = snapshot.saved
    if snapshot.edition is Edition.PRO and saved is not None and saved.info is not None:
        info = saved.info
        if info.expires is not None:
            return tr("Edition: Pro, valid until {1}. Licensed to {0}.", info.name, info.expires.isoformat())
        return tr("Edition: Pro. Licensed to {0}.", info.name)
    if snapshot.edition is Edition.TRIAL:
        return tr("Edition: Free, with a Pro trial. Trial days remaining: {0}.", snapshot.trial.days_remaining)
    return free_edition_text(snapshot)


def edition_state_text(snapshot: LicenseSnapshot) -> str:
    """The same state without the customer name or email, for reports a user may share.

    Diagnostics and any copied report use this, so PII from a license never leaves the machine
    with a support bundle.
    """
    if snapshot.edition is Edition.PRO:
        saved = snapshot.saved
        if saved is not None and saved.info is not None and saved.info.expires is not None:
            return tr("Edition: Pro, valid until {0}.", saved.info.expires.isoformat())
        return tr("Edition: Pro.")
    if snapshot.edition is Edition.TRIAL:
        return tr("Edition: Free, with a Pro trial. Trial days remaining: {0}.", snapshot.trial.days_remaining)
    return free_edition_text(snapshot)


def free_edition_text(snapshot: LicenseSnapshot) -> str:
    status = snapshot.trial.status
    if status is TrialStatus.NOT_STARTED:
        text = tr("Edition: Free. The Pro trial has not started. Free features work without a license.")
    elif status is TrialStatus.CLOCK_ROLLED_BACK:
        text = tr("Edition: Free. The Pro trial is stopped because the computer clock was set earlier than a date TextBridge already saw. Set the correct date and time, or contact the developer.")
    elif status is TrialStatus.TAMPERED:
        text = tr("Edition: Free. The Pro trial is not available because its saved record could not be verified. Contact the developer.")
    elif status is TrialStatus.UNAVAILABLE:
        text = tr("Edition: Free. The Pro trial could not be saved on this computer, so it is not available.")
    else:
        text = tr("Edition: Free. The Pro trial has ended, so Pro features are locked. All free features still work.")
    if snapshot.saved is not None and not snapshot.saved.is_valid:
        text += " " + tr("The saved license key cannot be used.") + " " + problem_text(snapshot.saved)
    return text


def problem_text(result: LicenseResult) -> str:
    """Why a key was refused, in words a person can act on."""
    status = result.status
    if status is LicenseStatus.NO_PUBLIC_KEY:
        return tr("This copy of TextBridge cannot check license keys yet. Contact the developer.")
    if status is LicenseStatus.BAD_FORMAT:
        return tr("The license key is incomplete or has a typing mistake. Check it and try again. Spaces and hyphens do not matter.")
    if status is LicenseStatus.UNSUPPORTED_VERSION:
        return tr("This license key uses a newer format than this copy of TextBridge understands. Install the latest version of TextBridge, or contact the developer.")
    if status is LicenseStatus.BAD_SIGNATURE:
        return tr("The license key is not genuine or was changed. Check it and try again.")
    if status is LicenseStatus.WRONG_PRODUCT:
        return tr("This license key is for a different product.")
    if status is LicenseStatus.WRONG_EDITION:
        return tr("This license key is not for the Pro edition.")
    if status is LicenseStatus.EXPIRED:
        expires = result.info.expires.isoformat() if result.info and result.info.expires else ""
        return tr("This license key expired on {0}. Contact the developer to renew it.", expires)
    if status is LicenseStatus.WRONG_MACHINE:
        return tr("This license key is for a different computer. Send your machine ID to the developer to get a key for this computer.")
    return ""


def accepted_text(result: LicenseResult) -> str:
    name = result.info.name if result.info else ""
    return tr("License accepted. TextBridge Pro is now active. Thank you, {0}.", name)


def startup_text(snapshot: LicenseSnapshot, trial_end_notice_shown: bool) -> Optional[str]:
    """The message announced when the program starts, or None when there is nothing to say."""
    if snapshot.edition is Edition.TRIAL:
        return tr("Pro trial days remaining: {0}.", snapshot.trial.days_remaining)
    if snapshot.edition is Edition.FREE and snapshot.trial.status is TrialStatus.NOT_STARTED:
        return tr("TextBridge is running in the free edition. Free features work without a license. Press Ctrl+L for license options.")
    if snapshot.edition is Edition.FREE and (trial_end_notice_shown or snapshot.trial.status is not TrialStatus.EXPIRED):
        return tr("Pro features are locked. Free features still work. Press Ctrl+L for license options.")
    return None


def trial_ended_text() -> str:
    return tr("The TextBridge Pro trial has ended. TextBridge still opens and all free features keep working, but Pro features are locked. To buy a Pro license, contact the developer using the details below, or enter a license key if you already have one.")


def feature_locked_text(feature: str) -> str:
    return tr("{0} is a feature of the TextBridge Pro edition. The free edition keeps working as before. You can enter a license key, or contact the developer to buy one.", feature)


def license_information_text(snapshot: LicenseSnapshot, machine_id: str) -> str:
    """Everything a customer needs to know about this copy, without exposing the full key."""
    lines = [tr("TextBridge license information"), "", edition_text(snapshot), tr("Machine ID") + ": " + machine_id, ""]
    if snapshot.saved is not None and snapshot.saved.info is not None:
        info = snapshot.saved.info
        lines.append(tr("Licensed to") + ": " + info.name)
        if info.email:
            lines.append(tr("Email") + ": " + info.email)
        if info.expires is not None:
            lines.append(tr("Valid until") + ": " + info.expires.isoformat())
    else:
        lines.append(tr("No license key is saved on this computer."))
    lines.extend(["", tr("Offline limits"), tr(
        "TextBridge checks licenses and the trial on this computer without internet. The trial starts only when you choose it, lasts 14 days, and never stops the free features. Setting the computer clock back can pause the trial until the correct date is restored. A license key is tied to this computer; contact the developer to move it to a new computer.")])
    return "\n".join(lines)

