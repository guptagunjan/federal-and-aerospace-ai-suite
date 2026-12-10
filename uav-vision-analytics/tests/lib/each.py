# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Run one check over many items as a single test; the failure lists every offending item."""


from _pytest.outcomes import OutcomeException, Skipped


def each(items, check):
    items = list(items)
    assert items, "nothing to check: the discovery found no items"
    problems = []
    for item in items:
        try:
            check(*item) if isinstance(item, tuple) else check(item)
        except Skipped:
            raise
        except (Exception, OutcomeException) as exc:
            text = " ".join(str(exc).split())[:300]
            problems.append(f"{item if not isinstance(item, tuple) else ':'.join(map(str, item))}: {text}")
    assert not problems, f"{len(problems)} of {len(items)} failed:\n  " + "\n  ".join(problems)
