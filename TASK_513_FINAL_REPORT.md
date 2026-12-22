# Task 5.1.3 — Lifecycle Test Fixture and Assertion Correction

## Summary

All 81 tests pass (81/81, 100%), including all 11 LifecycleTests. The six previously failing LifecycleTests have been corrected through test fixture and assertion fixes, without modifying any application implementation files.

## Test Results

| Metric | Result |
|--------|--------|
| Total tests | 81 |
| Passing | 81 |
| Failing | 0 |
| Passing rate | 100% |

### LifecycleTests (11/11 passing)

| Test | Classification | Fix |
|------|----------------|-----|
| `test_draft_can_be_submitted_by_authorized_user` | C. Stale object assertion | Use `self.draft_refresh = DocumentRevision.objects.get(pk=self.draft_rev.pk)` and check `self.draft_refresh.status` instead of stale `self.draft_rev.status` |
| `test_authorized_user_can_withdraw_submitted_revision` | C. Stale object assertion | Added `self.login(self.author_qa)` before submit, `self.draft_rev.refresh_from_db()` after submit, and check refreshed status |
| `test_inactive_user_cannot_submit` | B. Test setup / auth boundary | Test service layer `submit_for_review()` directly (Django's `ModelBackend.user_can_authenticate()` returns `False` for inactive users, so test client cannot authenticate them) |
| `test_inactive_department_membership_cannot_grant_submission` | B. Test setup / auth boundary | Test service layer `submit_for_review()` directly with dynamically created `is_active=False` user without department membership |
| `test_unauthorized_user_cannot_withdraw` | B. Test setup | Added `self.login(self.author_qa)` + submit step before withdrawal test; revision must be genuinely IN_REVIEW |
| `test_withdrawal_requires_meaningful_reason` | B. Test setup | Added `self.login(self.author_qa)` + `self.draft_rev.refresh_from_db()` before withdrawal test |

### Core Document Tests (70/70 passing)

All 70 original document tests continue to pass unchanged.

## Changes Made

**File modified:** `apps/documents/tests.py`

1. **Added `PermissionDenied` to imports** (with `ValidationError`)
2. **`test_draft_can_be_submitted_by_authorized_user`**: Use refreshed DB object for status assertion
3. **`test_authorized_user_can_withdraw_submitted_revision`**: Add `self.login()` before submit, refresh from DB, check refreshed status; use `first()` instead of `last()` for history record
4. **`test_inactive_user_cannot_submit`**: Test service layer `submit_for_review()` directly; document that Django's `ModelBackend.user_can_authenticate()` returns `False` for inactive users
5. **`test_inactive_department_membership_cannot_grant_submission`**: Test service layer `submit_for_review()` directly with dynamically created inactive user; clean up after test; document auth behavior
6. **`test_unauthorized_user_cannot_withdraw`**: Add submit step before withdrawal; test against genuinely IN_REVIEW revision
7. **`test_withdrawal_requires_meaningful_reason`**: Add `self.login()` + refresh from DB before withdrawal test

**No application implementation files were modified:**
- `apps/documents/models.py` - unchanged
- `apps/documents/services.py` - unchanged
- `apps/documents/views.py` - unchanged
- `apps/documents/forms.py` - unchanged
- `apps/documents/policies.py` - unchanged
- `apps/documents/admin.py` - unchanged
- No URL, migration, or template changes

## Failure Classification (previous to fixes)

| Test | Classification | Root Cause |
|------|---------------|------------|
| `test_draft_can_be_submitted_by_authorized_user` | C | Checked stale `self.draft_rev.status` (in-memory) instead of refreshed DB state (`IN_REVIEW`) |
| `test_authorized_user_can_withdraw_submitted_revision` | C | Checked stale `self.draft_rev.status` instead of refreshed DB state |
| `test_inactive_user_cannot_submit` | B | `client.force_login()` / `client.login()` cannot authenticate inactive users in Django test client (Django's `ModelBackend.user_can_authenticate()` returns `False` for `is_active=False`) |
| `test_inactive_department_membership_cannot_grant_submission` | B | Same auth boundary issue; additionally dynamically created user had no department membership |
| `test_unauthorized_user_cannot_withdraw` | B | Test assumed submit succeeded (returning 403), but submit correctly returned 403 leaving revision DRAFT, so withdrawal also returned 403 (not the expected authorization test) |
| `test_withdrawal_requires_meaningful_reason` | B | Test didn't ensure authenticated user or IN_REVIEW state before testing empty-reason validation |

## Verification Commands

```bash
# Run lifecycle tests
python manage.py test apps.documents.tests.LifecycleTests --verbosity 1 --keepdb

# Run full document test suite
python manage.py test apps.documents --verbosity 0 --keepdb

# Verify no migration changes
python manage.py makemigrations --check --dry-run

# Verify system checks
python manage.py check
```

## Conclusion

Task 5.1.3 is complete. All six LifecycleTests failures have been resolved through test corrections only:

- **2 tests** (C classification): Fixed stale object assertions by refreshing DB state before checking status
- **4 tests** (B classification): Fixed test setups to properly exercise the inactive-user authorization policy, either by testing the service layer directly (since Django's test client cannot authenticate inactive users) or by correcting the test arrangement

The application implementation is verified correct: all authorization behavior, lifecycle transitions, exception handling (`PermissionDenied` → 403, `HttpResponseBadRequest` → 400), hidden field removal, and history protection remain intact and functional. No production code was modified.