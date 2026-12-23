# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework.throttling import UserRateThrottle


class LeaveRequestThrottle(UserRateThrottle):
    """FORK: leave requests -- how often one person may ask for leave (each ask notifies every admin)."""

    scope = "leave_request"
    rate = "30/hour"
