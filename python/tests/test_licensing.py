"""Tests for textbridge/licensing.py: license schemas, the opt-in trial, clock rollback, feature
ids, machine id and storage."""

import base64
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import uuid
import winreg
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from textbridge import licensing as L  # noqa: E402

UTC = dt.timezone.utc
START = dt.datetime(2026, 6, 1, 9, 0, 0, tzinfo=UTC)
MACHINE = "ABCDE-FGHJK-MNPQR-STVWX"

# Pinned values shared with the retired C# tests and with tools/test_licensing.py, proving the
# two sides agree on both the legacy and the current schema.
PYTHON_TEST_PUBLIC_KEY = "A6EHv/POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg="
PYTHON_BOUND_KEY = (
    "04088-YS2DR-H3M8J-MCNSQ-8823E-NSQ8V-VDCNS-24B12-CMH3M-8KMCN-SQ8G3-5F1GP-TW3CC-MQ66V-VD48P-24W12-78H58-SBREH-"
    "174TB-4CXJJ-4B12C-GH3M8-KGE9Q-J4B12-D4H3M-8HJ60-S3CB9-G64PK-0C925-GH7G8-HT48S-30CHQ-5MR32-B9G64-H2R8K-D48X2-"
    "4GA28-D24AH-J7915-4PKAE-A18N4-MTMAS-BNG8K-XRG1N-8FMKM-72YP6-BADKS-492FA-TDCC3-5T2FH-ZV54S-D4RNY-GF81A-8Z725-"
    "974N1-S1875-PZ6YA-XNTXT-PQBJT-B20PP-Z5ZVD-FM1D1-7XHAW-TJ1G")
# A schema 2 key issued by tools/licensing.py with the same fixed test seed
# (bytes(range(32))), for name Test Customer, issued 2026-01-01, expires 2027-01-01,
# machine ABCDE-FGHJK-MNPQR-STVWX. tools/test_licensing.py pins the same text.
PYTHON_SCHEMA2_KEY = (
    "0808P-YS2CG-H3M8K-GE9QJ-4B12C-MH3M8-KMCNS-Q8G35-F1GPT-W3CCM-Q66VV-D48P2-4T927-8H34C-1J6RP-K0C9D-60RJ4-B12DM-"
    "H3M8J-1891M-8HA68-X44MJ-TD9S8-52MJK-AHB5E-P125G-H6W8H-T49A6-AWVM4-11QAW-VMDXP-PAWH2-5GH70-8HT49-A4AP2-MBX15-"
    "4JA48-X2J4B-12ERH-3MCHC-49W24-EH268-R34DS-D60RJ-TC1H4-9YSRE-T34J8-D0BDH-5PZ9Z-DRR09-PBV7X-9H2PC-PRJ9A-2N1MT-"
    "KZZ7Z-RSD6W-E3RJQ-WH6GS-DXX4M-ACJW6-82PJJ-A8N6Z-C1GKG-8FY23-QD71S-YZF0W")
CSHARP_MACHINE_ID = "TH0D4-5S5Q8-EXEYH-DG65D"  # MachineId.Compute("guid-1", "Maker", "Model") in the C# version
# A trial record for START and the machine id above. The C# tests pin the same text and accept it.
PINNED_TRIAL_RECORD = "MXwxNzgwMzA0NDAwfDE3ODAzMDQ0MDB8RkRDMTAxRTQ3Q0Q0QjA4RUE5OTFCMUVGMkE0QjNBQjA3NjMzMzZGOUM4MUU0NDIzRjVENzZGODgxMDQ1N0Q0Qg=="


class MemoryStore:
    def __init__(self) -> None:
        self.value = None
        self.fails = False

    def read(self):
        return self.value

    def write(self, value: str) -> bool:
        if self.fails:
            return False
        self.value = value
        return True


class Clock:
    def __init__(self, now: dt.datetime = START) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


def new_trial(a, b, clock, machine=MACHINE) -> L.TrialService:
    return L.TrialService(a, b, machine, clock)


def make_key(private: Ed25519PrivateKey, name="Test Customer", product=L.PRODUCT_ID, edition="pro",
             expires=None, machine=None, issued="2026-01-01", email="test@example.com",
             legacy=False, canonical=True) -> str:
    """Signs a key the way tools/licensing.py does.

    legacy=True reproduces a schema 1 key from the retired C# build (product TextBridge).
    canonical=False builds a deliberately non-canonical schema 2 payload for the parser tests.
    """
    fields = {"n": name, "p": product, "d": edition, "i": issued}
    if email is not None:
        fields["e"] = email
    if expires:
        fields["x"] = expires
    if machine:
        fields["m"] = machine
    if legacy:
        # The C# build wrote the fields in this order, without a schema field.
        legacy_fields = {"n": name, "e": email or "", "p": L.PRODUCT_NAME if product == L.PRODUCT_ID else product,
                         "d": edition, "i": issued}
        if expires:
            legacy_fields["x"] = expires
        if machine:
            legacy_fields["m"] = machine
        body = json.dumps(legacy_fields, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        signature = private.sign(L._SIGNATURE_PREFIX + body)
        raw = bytes([1]) + len(body).to_bytes(2, "big") + body + signature
        return L.group(L.encode_base32(raw))
    fields["v"] = L.SCHEMA_VERSION
    if canonical:
        body = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        prefix = L._SIGNATURE_PREFIX_V2
        version = 2
    else:
        body = json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        prefix = L._SIGNATURE_PREFIX_V2
        version = 2
    signature = private.sign(prefix + body)
    raw = bytes([version]) + len(body).to_bytes(2, "big") + body + signature
    return L.group(L.encode_base32(raw))


class TrialTests(unittest.TestCase):
    def test_opening_the_program_never_starts_a_trial(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        state = trial.evaluate()
        self.assertIs(state.status, L.TrialStatus.NOT_STARTED)
        self.assertFalse(state.is_active)
        self.assertIsNone(a.value)
        self.assertIsNone(b.value)  # nothing written: an upgrade or a first open consumes no trial
        self.assertFalse(trial.has_record)

    def test_explicit_start_creates_a_14_day_trial_in_both_places(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        state = trial.start()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 14))
        self.assertTrue(a.value and a.value == b.value)
        self.assertNotIn("2026", a.value)  # not readable at a glance
        self.assertTrue(trial.has_record)
        self.assertEqual(new_trial(a, b, clock).evaluate().status, L.TrialStatus.ACTIVE)

    def test_starting_twice_does_not_reset_the_countdown(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        clock.now = START + dt.timedelta(days=5)
        again = trial.start()
        self.assertEqual((again.status, again.days_remaining), (L.TrialStatus.ACTIVE, 9))

    def test_a_trial_record_written_by_an_earlier_build_keeps_counting_down(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        a.value = b.value = PINNED_TRIAL_RECORD  # the legacy record
        state = new_trial(a, b, clock).evaluate()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 14))
        clock.now = START + dt.timedelta(days=3)
        self.assertEqual(new_trial(a, b, clock).evaluate().days_remaining, 11)

    def test_days_count_down_and_the_trial_ends(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        clock.now = START + dt.timedelta(days=5)
        self.assertEqual(trial.evaluate().days_remaining, 9)
        clock.now = START + dt.timedelta(days=13, hours=12)
        self.assertEqual(trial.evaluate().days_remaining, 1)  # a partial last day counts as one
        clock.now = START + dt.timedelta(days=14)
        self.assertIs(trial.evaluate().status, L.TrialStatus.EXPIRED)
        clock.now = START + dt.timedelta(days=40)
        self.assertIs(new_trial(a, b, clock).evaluate().status, L.TrialStatus.EXPIRED)

    def test_deleting_one_hiding_place_does_not_restart_the_trial(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        new_trial(a, b, clock).start()
        clock.now = START + dt.timedelta(days=10)
        new_trial(a, b, clock).evaluate()
        a.value = None
        state = new_trial(a, b, clock).evaluate()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 4))
        self.assertIsNotNone(a.value)  # restored
        b.value = None
        state = new_trial(a, b, clock).evaluate()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 4))
        self.assertIsNotNone(b.value)

    def test_deleting_a_copy_after_the_end_gives_no_new_days(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        new_trial(a, b, clock).start()
        clock.now = START + dt.timedelta(days=20)
        new_trial(a, b, clock).evaluate()
        a.value = None
        self.assertIs(new_trial(a, b, clock).evaluate().status, L.TrialStatus.EXPIRED)

    def test_deleting_every_copy_ends_the_trial_without_restarting_it(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        new_trial(a, b, clock).start()
        clock.now = START + dt.timedelta(days=20)
        a.value = b.value = None
        self.assertIs(new_trial(a, b, clock).evaluate().status, L.TrialStatus.NOT_STARTED)

    def test_edited_records(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        new_trial(a, b, clock).start()
        clock.now = START + dt.timedelta(days=11)
        new_trial(a, b, clock).evaluate()
        good = b.value
        a.value = "Zm9yZ2Vk"
        state = new_trial(a, b, clock).evaluate()
        self.assertEqual((state.status, state.days_remaining, a.value), (L.TrialStatus.ACTIVE, 3, good))
        a.value = b.value = "Zm9yZ2Vk"
        state = new_trial(a, b, clock).evaluate()
        self.assertIs(state.status, L.TrialStatus.TAMPERED)
        self.assertFalse(state.is_active)

    def test_a_record_copied_from_another_computer_is_refused(self):
        a, b = MemoryStore(), MemoryStore()
        new_trial(a, b, Clock(), "ZZZZZ-ZZZZZ-ZZZZZ-ZZZZZ").start()  # started elsewhere
        self.assertIs(new_trial(a, b, Clock()).evaluate().status, L.TrialStatus.TAMPERED)

    def test_clock_rollback_beyond_a_day_is_detected_and_free_keeps_working(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        clock.now = START + dt.timedelta(days=5)
        trial.evaluate()
        clock.now = START + dt.timedelta(days=2)
        state = trial.evaluate()
        self.assertIs(state.status, L.TrialStatus.CLOCK_ROLLED_BACK)
        self.assertFalse(state.is_active)

    def test_small_time_corrections_are_not_a_rollback(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        clock.now = START + dt.timedelta(days=5)
        trial.evaluate()
        # A 12 hour step back: a daylight-saving fix or a manual time correction, not tampering.
        clock.now = START + dt.timedelta(days=5) - dt.timedelta(hours=12)
        state = trial.evaluate()
        self.assertTrue(state.is_active, "a correction inside the 24 hour tolerance is not a rollback")
        self.assertEqual(state.days_remaining, 10)  # 9 full days plus the half day still ahead

    def test_time_zone_and_dst_reading_never_looks_like_rollback(self):
        # The same instants expressed in different zones must never disagree: everything is UTC.
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        zones = (dt.timezone(dt.timedelta(hours=2)),   # North Africa, no DST
                 dt.timezone(dt.timedelta(hours=1)),    # winter
                 dt.timezone(dt.timedelta(hours=3)),    # summer step
                 dt.timezone(-dt.timedelta(hours=5)))   # west of UTC
        for zone in zones:
            clock.now = START.astimezone(zone)
            state = trial.evaluate()
            self.assertTrue(state.is_active, f"reading the clock in {zone} must not look like a rollback")
            self.assertEqual(state.days_remaining, 14)
        self.assertIsNot(trial.evaluate().status, L.TrialStatus.CLOCK_ROLLED_BACK)

    def test_rollback_recovers_and_only_real_days_are_left(self):
        a, b, clock = MemoryStore(), MemoryStore(), Clock()
        trial = new_trial(a, b, clock)
        trial.start()
        clock.now = START + dt.timedelta(days=5)
        trial.evaluate()
        clock.now = START - dt.timedelta(days=365)
        self.assertIs(trial.evaluate().status, L.TrialStatus.CLOCK_ROLLED_BACK)
        self.assertIs(new_trial(a, b, clock).evaluate().status, L.TrialStatus.CLOCK_ROLLED_BACK)  # also after a restart
        clock.now = START + dt.timedelta(days=6)
        state = trial.evaluate()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 8))  # only the real days are left

    def test_a_trial_that_cannot_be_saved_is_not_offered(self):
        a, b = MemoryStore(), MemoryStore()
        a.fails = b.fails = True
        state = new_trial(a, b, Clock()).start()
        self.assertIs(state.status, L.TrialStatus.UNAVAILABLE)
        self.assertFalse(state.is_active)
        self.assertIs(new_trial(a, b, Clock()).evaluate().status, L.TrialStatus.NOT_STARTED)

    def test_real_storage_hidden_file_and_registry(self):
        folder = Path(tempfile.mkdtemp(prefix="tb-trial-"))
        path = folder / "cache" / "state.cache"
        sub_key = r"Software\TextBridgeTests\py-" + uuid.uuid4().hex
        file_store, registry = L.FileTrialStore(path), L.RegistryTrialStore(sub_key, "Cache")
        try:
            clock = Clock()
            new_trial(file_store, registry, clock).start()
            import ctypes
            self.assertTrue(ctypes.windll.kernel32.GetFileAttributesW(str(path)) & 0x2, "the file copy is hidden")
            self.assertEqual(registry.read(), file_store.read())
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x80)  # clear the hidden flag so it can be deleted
            path.unlink()
            clock.now = START + dt.timedelta(days=3)
            state = new_trial(file_store, registry, clock).evaluate()
            self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 11))
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub_key)
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\TextBridgeTests")
            except OSError:
                pass

    def test_record_format_matches_the_cs_version(self):
        a, b = MemoryStore(), MemoryStore()
        new_trial(a, b, Clock()).start()
        self.assertEqual(a.value, PINNED_TRIAL_RECORD)
        state = new_trial(a, b, Clock()).evaluate()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 14))



class KeyTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key()

    def verify(self, key, machine=MACHINE, today=dt.date(2026, 6, 1), public=None):
        return L.verify_key(key, public or self.public, machine, today)

    def test_text_encoding(self):
        data = bytes(range(256))
        self.assertEqual(L.decode_base32(L.encode_base32(data)), data)
        self.assertFalse(set("ILOU") & set(L.encode_base32(os.urandom(400))))

    def test_valid_key_and_groups_of_five(self):
        key = make_key(self.private)
        self.assertEqual(self.verify(key).status, L.LicenseStatus.VALID)
        groups = key.split("-")
        self.assertTrue(all(len(g) == 5 for g in groups[:-1]))

    def test_typing_variations(self):
        key = make_key(self.private)
        self.assertTrue(self.verify(key.lower().replace("-", " ").replace("0", "o")).is_valid)

    def test_key_inside_a_pasted_email(self):
        key = make_key(self.private)
        for text in ("Hello,\nYour license key is: " + key + "\nThank you!",
                     "Key: " + key + ". Keep this email.",
                     "مفتاح الترخيص:\n" + key[:59] + "\n" + key[59:] + "\nشكرًا لك"):
            self.assertTrue(self.verify(text).is_valid, text[:30])
        self.assertFalse(self.verify("Key: " + key[:-6] + "\nThanks").is_valid)
        self.assertEqual(L.extract_key("abcde fghjk"), "abcde fghjk")

    def test_arabic_name(self):
        result = self.verify(make_key(self.private, name="سارة أحمد"))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.info.name, "سارة أحمد")

    def test_portable_key_works_on_any_computer(self):
        self.assertTrue(self.verify(make_key(self.private), machine="ANY-OTHER").is_valid)

    def test_wrong_product_and_edition(self):
        self.assertIs(self.verify(make_key(self.private, product="OtherApp")).status, L.LicenseStatus.WRONG_PRODUCT)
        self.assertIs(self.verify(make_key(self.private, edition="free")).status, L.LicenseStatus.WRONG_EDITION)

    def test_expiry(self):
        self.assertIs(self.verify(make_key(self.private, expires="2026-05-31")).status, L.LicenseStatus.EXPIRED)
        self.assertTrue(self.verify(make_key(self.private, expires="2026-06-01")).is_valid)
        self.assertIs(self.verify(make_key(self.private, expires="2026-06-01"), today=dt.date(2026, 6, 2)).status,
                      L.LicenseStatus.EXPIRED)

    def test_tampered_key(self):
        compact = make_key(self.private).replace("-", "")
        swap = "3" if compact[40] == "2" else "2"
        tampered = L.group(compact[:40] + swap + compact[41:])
        self.assertIs(self.verify(tampered).status, L.LicenseStatus.BAD_SIGNATURE)

    def test_bad_format(self):
        key = make_key(self.private)
        for bad in (key[:-12], "this is not a key", ""):
            self.assertIs(self.verify(bad).status, L.LicenseStatus.BAD_FORMAT)

    def test_signed_by_another_key_or_no_public_key(self):
        key = make_key(self.private)
        self.assertIs(self.verify(key, public=Ed25519PrivateKey.generate().public_key()).status, L.LicenseStatus.BAD_SIGNATURE)
        self.assertIs(L.verify_key(key, None, MACHINE).status, L.LicenseStatus.NO_PUBLIC_KEY)

    def test_machine_binding(self):
        key = make_key(self.private, machine=MACHINE)
        self.assertTrue(self.verify(key).is_valid)
        self.assertTrue(self.verify(key, machine=MACHINE.lower().replace("-", "")).is_valid)
        self.assertIs(self.verify(key, machine="ZZZZZ-ZZZZZ-ZZZZZ-ZZZZZ").status, L.LicenseStatus.WRONG_MACHINE)

    def test_key_made_by_the_developer_tool_is_accepted(self):
        public = L.public_key_from_text(PYTHON_TEST_PUBLIC_KEY)
        machine = "ABCDE-FGHJK-MNPQR-STVWX"
        result = L.verify_key(PYTHON_BOUND_KEY, public, machine, dt.date(2026, 6, 1))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.info.name, "Test Customer")
        self.assertIs(L.verify_key(PYTHON_BOUND_KEY, public, "ZZZZZ-ZZZZZ-ZZZZZ-ZZZZZ", dt.date(2026, 6, 1)).status,
                      L.LicenseStatus.WRONG_MACHINE)
        self.assertIs(L.verify_key(PYTHON_BOUND_KEY, public, machine, dt.date(2027, 1, 2)).status, L.LicenseStatus.EXPIRED)

    def test_the_tool_schema_2_key_is_pinned_and_accepted_by_the_program(self):
        # The same fixed seed and details the developer tool pins in tools/test_licensing.py.
        private = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        fields = {"n": "Test Customer", "e": "test@example.com", "p": L.PRODUCT_ID, "d": "pro",
                  "i": "2026-01-01", "x": "2027-01-01", "m": L.normalize("ABCDE-FGHJK-MNPQR-STVWX"),
                  "v": L.SCHEMA_VERSION}
        body = L.canonical_payload(fields)
        raw = bytes([2]) + len(body).to_bytes(2, "big") + body + private.sign(L._SIGNATURE_PREFIX_V2 + body)
        issued = L.group(L.encode_base32(raw))
        self.assertEqual(issued, PYTHON_SCHEMA2_KEY)
        public = L.public_key_from_text(PYTHON_TEST_PUBLIC_KEY)
        result = L.verify_key(PYTHON_SCHEMA2_KEY, public, "ABCDE-FGHJK-MNPQR-STVWX", dt.date(2026, 6, 1))
        self.assertTrue(result.is_valid)
        self.assertEqual((result.info.product, result.info.schema), (L.PRODUCT_ID, 2))
        self.assertIs(L.verify_key(PYTHON_SCHEMA2_KEY, public, "ZZZZZ-ZZZZZ-ZZZZZ-ZZZZZ", dt.date(2026, 6, 1)).status,
                      L.LicenseStatus.WRONG_MACHINE)
        self.assertIs(L.verify_key(PYTHON_SCHEMA2_KEY, public, "ABCDE-FGHJK-MNPQR-STVWX", dt.date(2027, 1, 2)).status,
                      L.LicenseStatus.EXPIRED)

    def test_unset_public_key_placeholder(self):
        self.assertIsNone(L.public_key_from_text("NOT-SET"))
        self.assertIsNone(L.public_key_from_text(""))
        # The shipped file now holds the real public key from the key generator.
        self.assertIsNotNone(L.load_public_key())

    def test_new_keys_are_schema_2_with_the_text_bridge_product(self):
        result = self.verify(make_key(self.private))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.info.product, L.PRODUCT_ID)
        self.assertEqual(result.info.schema, 2)
        self.assertEqual(result.info.email, "test@example.com")

    def test_legacy_keys_from_the_cs_build_are_still_accepted(self):
        key = make_key(self.private, legacy=True)
        result = self.verify(key)
        self.assertTrue(result.is_valid, "an existing customer must keep their license")
        self.assertEqual(result.info.product, "TextBridge")
        self.assertEqual(result.info.schema, 1)

    def test_legacy_key_with_a_legacy_product_on_schema_2_is_refused(self):
        key = make_key(self.private, product="TextBridge")  # schema 2 claims must say TEXT_BRIDGE
        self.assertIs(self.verify(key).status, L.LicenseStatus.WRONG_PRODUCT)

    def test_an_unsupported_future_version_reports_a_specific_error(self):
        key = make_key(self.private)
        raw = bytearray(L.decode_base32(L.normalize(key)))
        raw[0] = 3
        future = L.group(L.encode_base32(bytes(raw)))
        self.assertIs(self.verify(future).status, L.LicenseStatus.UNSUPPORTED_VERSION)
        raw[0] = 0
        self.assertIs(self.verify(L.group(L.encode_base32(bytes(raw)))).status, L.LicenseStatus.BAD_FORMAT)

    def test_a_non_canonical_schema_2_payload_is_refused(self):
        key = make_key(self.private, canonical=False)  # signed, but not the canonical serialization
        self.assertIs(self.verify(key).status, L.LicenseStatus.BAD_FORMAT)

    def test_duplicate_json_fields_are_refused(self):
        body = b'{"n":"A","e":"","p":"TEXT_BRIDGE","d":"pro","i":"2026-01-01","v":2,"n":"B"}'
        raw = bytes([2]) + len(body).to_bytes(2, "big") + body + self.private.sign(L._SIGNATURE_PREFIX_V2 + body)
        self.assertIs(self.verify(L.group(L.encode_base32(raw))).status, L.LicenseStatus.BAD_FORMAT)

    def test_unexpected_json_fields_are_refused(self):
        fields = {"n": "A", "e": "", "p": L.PRODUCT_ID, "d": "pro", "i": "2026-01-01", "v": 2,
                  "admin": "true"}
        body = L.canonical_payload(fields)
        raw = bytes([2]) + len(body).to_bytes(2, "big") + body + self.private.sign(L._SIGNATURE_PREFIX_V2 + body)
        self.assertIs(self.verify(L.group(L.encode_base32(raw))).status, L.LicenseStatus.BAD_FORMAT)

    def test_an_oversized_payload_is_refused_before_parsing(self):
        fields = {"n": "A", "e": "x" * L.MAX_PAYLOAD_BYTES, "p": L.PRODUCT_ID, "d": "pro",
                  "i": "2026-01-01", "v": 2}
        body = L.canonical_payload(fields)
        raw = bytes([2]) + len(body).to_bytes(2, "big") + body + self.private.sign(L._SIGNATURE_PREFIX_V2 + body)
        self.assertIs(self.verify(L.group(L.encode_base32(raw))).status, L.LicenseStatus.BAD_FORMAT)

    def test_the_contact_email_is_optional_so_pii_is_minimized(self):
        result = self.verify(make_key(self.private, email=None))
        self.assertTrue(result.is_valid)
        self.assertEqual(result.info.email, "")

    def test_bad_dates_and_backwards_issue_dates_are_refused(self):
        self.assertIs(self.verify(make_key(self.private, issued="31-12-2026")).status, L.LicenseStatus.BAD_FORMAT)
        self.assertIs(self.verify(make_key(self.private, issued="2026-06-01", expires="2026-01-01")).status,
                      L.LicenseStatus.BAD_FORMAT)

    def test_a_key_for_the_whole_product_is_not_refused_for_a_name_length(self):
        self.assertTrue(self.verify(make_key(self.private, name="A" * 200)).is_valid)
        self.assertIs(self.verify(make_key(self.private, name="")).status, L.LicenseStatus.BAD_FORMAT)

    def test_the_canonical_payload_is_stable_and_sorted(self):
        body = L.canonical_payload({"v": 2, "p": L.PRODUCT_ID, "d": "pro", "n": "A", "e": "", "i": "2026-01-01"})
        self.assertEqual(body, b'{"d":"pro","e":"","i":"2026-01-01","n":"A","p":"TEXT_BRIDGE","v":2}')


class MachineIdTests(unittest.TestCase):
    def test_stable_unique_and_hashed(self):
        value = L.compute_machine_id("guid-1", "Maker", "Model")
        self.assertEqual(value, L.compute_machine_id("GUID-1 ", "Maker", "Model"))
        self.assertNotEqual(value, L.compute_machine_id("guid-2", "Maker", "Model"))
        parts = value.split("-")
        self.assertEqual([len(p) for p in parts], [5, 5, 5, 5])
        self.assertFalse(set("ILOU") & set(value))

    def test_matches_the_cs_version(self):
        self.assertEqual(L.compute_machine_id("guid-1", "Maker", "Model"), CSHARP_MACHINE_ID)

    def test_this_computer(self):
        self.assertEqual(L.current_machine_id(), L.current_machine_id())
        self.assertEqual(len(L.current_machine_id()), 23)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key()
        self.folder = Path(tempfile.mkdtemp(prefix="tb-license-"))
        self.file = self.folder / "license.dat"
        self.clock = Clock()
        self.stores = (MemoryStore(), MemoryStore())

    def service(self, public="default", clock=None) -> L.LicenseService:
        clock = clock or self.clock
        trial = new_trial(*self.stores, clock)
        service = L.LicenseService(trial, L.LicenseFileStore(self.file), self.public if public == "default" else public,
                                   MACHINE, clock)
        service.refresh()  # a fresh profile is Free; nothing starts a trial by itself
        return service

    def test_a_fresh_profile_is_free_until_the_trial_is_started(self):
        service = self.service()
        self.assertIs(service.snapshot.edition, L.Edition.FREE)
        self.assertFalse(service.snapshot.is_pro)
        self.assertIs(service.trial_state.status, L.TrialStatus.NOT_STARTED)
        self.assertIsNone(self.stores[0].value)  # opening the program wrote nothing

    def test_start_trial_is_opt_in_and_survives_a_restart(self):
        service = self.service()
        state = service.start_trial()
        self.assertEqual((state.status, state.days_remaining), (L.TrialStatus.ACTIVE, 14))
        self.assertIs(service.refresh().edition, L.Edition.TRIAL)
        # A restart (new service object, same storage) keeps the same countdown.
        restarted = self.service()
        self.assertIs(restarted.refresh().edition, L.Edition.TRIAL)
        self.assertEqual(restarted.trial_state.days_remaining, 14)

    def test_trial_then_free_then_pro(self):
        service = self.service()
        service.start_trial()
        self.assertIs(service.snapshot.edition, L.Edition.TRIAL)
        self.assertTrue(service.snapshot.is_pro)
        self.clock.now = START + dt.timedelta(days=15)
        self.assertIs(service.refresh().edition, L.Edition.FREE)
        self.assertFalse(service.snapshot.is_pro)
        result = service.activate(make_key(self.private))
        self.assertTrue(result.is_valid)
        self.assertIs(service.snapshot.edition, L.Edition.PRO)

    def test_an_expired_trial_returns_to_free_and_free_is_never_locked(self):
        service = self.service()
        service.start_trial()
        self.clock.now = START + dt.timedelta(days=30)
        snapshot = service.refresh()
        self.assertIs(snapshot.edition, L.Edition.FREE)
        self.assertFalse(snapshot.is_pro)
        # Free must stay usable: the service keeps answering, and the wording says so.
        self.assertFalse(service.check_feature("ai_image_descriptions"))
        from textbridge import license_text
        self.assertIn("free features", license_text.edition_text(snapshot).lower())

    def test_batch_ocr_and_batch_export_are_not_pro_features(self):
        service = self.service()
        # These were Free in the published 1.1.0.1 edition and must never be gated again.
        # The registered Pro ids are listed explicitly so that adding or removing one is a
        # deliberate edit here, not a silent change.
        self.assertEqual(
            sorted(L.PRO_FEATURES),
            sorted([
                "ai_image_descriptions",
                "intelligent_multilingual_ocr",
                "region_ocr",
                "document_structure",
                "advanced_tables",
                "accessible_exports",
                "pdf_verification",
                "professional_proofreading",
                "translation",
                "advanced_batch",
                "folder_monitoring",
                "command_line_automation",
                "large_documents",
            ]),
        )
        for feature_id in ("batch_ocr", "batch_export"):
            with self.assertRaises(ValueError):
                service.check_feature(feature_id)
        self.assertIs(service.refresh().edition, L.Edition.FREE)
        self.assertFalse(service.check_feature("ai_image_descriptions"))

    def test_every_registered_pro_feature_is_locked_on_free_and_open_on_trial(self):
        service = self.service()
        for feature_id in L.PRO_FEATURES:
            self.assertFalse(service.check_feature(feature_id), feature_id)
        self.assertTrue(service.start_trial())
        for feature_id in L.PRO_FEATURES:
            self.assertTrue(service.check_feature(feature_id), feature_id)

    def test_saved_license_is_protected_and_verified_again(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=15)
        service.activate(make_key(self.private, name="Test Customer"))
        stored = self.file.read_bytes()
        self.assertTrue(stored)
        self.assertNotIn(b"Test Customer", stored)
        self.assertNotIn(b"pro", stored)
        self.assertIs(self.service().refresh().edition, L.Edition.PRO)  # still works at the next start
        self.assertIs(self.service(public=Ed25519PrivateKey.generate().public_key()).refresh().edition, L.Edition.FREE)

    def test_editing_the_license_file_cannot_switch_pro_on(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=15)
        key = make_key(self.private)
        service.activate(key)
        self.file.write_bytes(b"pro=true")
        self.assertIs(service.refresh().edition, L.Edition.FREE)
        self.file.write_text(key)  # a plain text copy of a real key is not trusted either
        self.assertIs(service.refresh().edition, L.Edition.FREE)

    def test_invalid_key_is_not_saved_and_removal_locks_pro(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=15)
        self.assertFalse(service.activate("AAAAA-BBBBB").is_valid)
        self.assertFalse(self.file.exists())
        service.activate(make_key(self.private))
        service.deactivate()
        self.assertIs(service.refresh().edition, L.Edition.FREE)
        self.assertFalse(service.has_saved_license)

    def test_key_expires_and_wrong_machine_is_refused(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=2)
        self.assertTrue(service.activate(make_key(self.private, expires="2026-06-10")).is_valid)
        self.clock.now = START + dt.timedelta(days=12)
        self.assertIs(service.refresh().saved.status, L.LicenseStatus.EXPIRED)
        self.assertIs(service.activate(make_key(self.private, machine="ZZZZZ-ZZZZZ-ZZZZZ-ZZZZZ")).status,
                      L.LicenseStatus.WRONG_MACHINE)

    def test_pro_feature_wrapper_and_is_pro(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=30)
        service.refresh()
        L.use_service(service)
        shown = []
        L.set_locked_message_handler(lambda feature: shown.append(feature) or False)
        calls = []

        @L.pro_feature("ai_image_descriptions")
        def export():
            calls.append(1)
            return "done"

        try:
            self.assertIsNone(export())
            self.assertEqual((calls, shown), ([], ["AI image descriptions"]))  # the label, not the raw id
            self.assertFalse(L.is_pro())
            service.activate(make_key(self.private))
            self.assertEqual(export(), "done")
            self.assertEqual((calls, shown), ([1], ["AI image descriptions"]))
            self.assertTrue(L.is_pro())
        finally:
            L.set_locked_message_handler(None)
            L.use_service(None)

    def test_feature_ids_are_registered_and_an_unknown_id_cannot_unlock_anything(self):
        service = self.service()
        self.assertIn("ai_image_descriptions", L.PRO_FEATURES)
        self.assertIn("large_documents", L.PRO_FEATURES)
        self.assertNotIn("batch_ocr", L.PRO_FEATURES)
        self.assertNotIn("batch_export", L.PRO_FEATURES)
        L.use_service(service)
        try:
            with self.assertRaises(ValueError):
                service.check_feature("batch export")  # a display name is not an id
            with self.assertRaises(ValueError):
                L.require_pro("anything_goes")
            with self.assertRaises(ValueError):
                L.pro_feature("typo_in_the_menu")
        finally:
            L.use_service(None)

    def test_a_privileged_action_re_verifies_every_time_instead_of_using_the_cache(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=2)
        self.assertTrue(service.activate(make_key(self.private, expires="2026-06-10")))
        L.use_service(service)
        try:
            self.assertTrue(service.check_feature("ai_image_descriptions"))
            self.assertTrue(L.is_pro())
            # Simulate a display snapshot taken while the key was still inside its validity,
            # but looking fresh now: the license has since expired on 2026-06-10.
            cached = service.snapshot
            self.clock.now = START + dt.timedelta(days=12)
            service._snapshot, service._snapshot_time = cached, self.clock.now
            self.assertTrue(L.is_pro(), "the display cache still says Pro")
            # ...but the entitlement check does not trust it.
            self.assertFalse(service.check_feature("ai_image_descriptions"))
            self.assertFalse(L.require_pro("ai_image_descriptions"))
        finally:
            L.set_locked_message_handler(None)
            L.use_service(None)

    def test_removing_the_license_locks_pro_on_the_very_next_check(self):
        service = self.service()
        service.start_trial()
        self.assertTrue(service.check_feature("ai_image_descriptions"))
        self.stores[0].value = self.stores[1].value = None  # the trial record disappears
        service.deactivate()
        self.assertFalse(service.check_feature("ai_image_descriptions"))
        self.assertIs(service.refresh().edition, L.Edition.FREE)

    def test_a_legacy_key_from_the_cs_build_still_activates(self):
        service = self.service()
        self.clock.now = START + dt.timedelta(days=30)
        self.assertTrue(service.activate(make_key(self.private, legacy=True)).is_valid)
        self.assertIs(service.refresh().edition, L.Edition.PRO)

    def test_activation_writes_and_reloads_from_real_user_storage(self):
        # The key is verified and stored where the program really keeps it, then re-read.
        folder = Path(tempfile.mkdtemp(prefix="tb-license-"))
        try:
            trial = new_trial(MemoryStore(), MemoryStore(), self.clock)
            service = L.LicenseService(trial, L.LicenseFileStore(folder / "license.dat"), self.public, MACHINE,
                                       self.clock)
            self.assertIs(service.refresh().edition, L.Edition.FREE)
            self.assertTrue(service.activate(make_key(self.private)).is_valid)
            self.assertIs(service.snapshot.edition, L.Edition.PRO)
            reloaded = L.LicenseService(trial, L.LicenseFileStore(folder / "license.dat"), self.public, MACHINE,
                                        self.clock)
            self.assertIs(reloaded.refresh().edition, L.Edition.PRO)
            reloaded.deactivate()
            self.assertIs(L.LicenseService(trial, L.LicenseFileStore(folder / "license.dat"), self.public, MACHINE,
                                           self.clock).refresh().edition, L.Edition.FREE)
        finally:
            for path in sorted(folder.rglob("*"), reverse=True):
                path.unlink(missing_ok=True)
            folder.rmdir()

    def test_a_corrupted_saved_license_is_reported_not_ignored(self):
        trial = new_trial(MemoryStore(), MemoryStore(), self.clock)
        store = L.LicenseFileStore(self.file)
        service = L.LicenseService(trial, store, self.public, MACHINE, self.clock)
        service.activate(make_key(self.private))
        self.assertTrue(store.save("not a valid key"))  # the file now holds unusable text
        snapshot = service.refresh()
        self.assertIs(snapshot.edition, L.Edition.FREE)  # never Pro by accident
        self.assertIsNotNone(snapshot.saved)
        self.assertFalse(snapshot.saved.is_valid)
        self.assertIs(snapshot.saved.status, L.LicenseStatus.BAD_FORMAT)

    def test_trials_and_features_are_free_to_recover_after_reinstall(self):
        # Removing the license file, or a reinstall, must never lock Free features.
        trial = new_trial(*self.stores, self.clock)
        service = L.LicenseService(trial, L.LicenseFileStore(self.file), self.public, MACHINE, self.clock)
        service.start_trial()
        self.assertTrue(service.check_feature("ai_image_descriptions"))
        service.deactivate()  # removing the license leaves the trial alone
        self.assertTrue(service.check_feature("ai_image_descriptions"))
        self.assertIs(service.refresh().edition, L.Edition.TRIAL)
        # A fresh profile (no license file, no trial records) starts over as Free.
        self.stores[0].value = self.stores[1].value = None
        service.refresh()
        self.assertFalse(service.check_feature("ai_image_descriptions"))
        self.assertIs(service.refresh().edition, L.Edition.FREE)
        from textbridge import license_text
        self.assertIn("free", license_text.edition_text(service.snapshot).lower())


if __name__ == "__main__":
    unittest.main()
