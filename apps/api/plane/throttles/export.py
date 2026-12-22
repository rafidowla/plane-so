# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework.throttling import UserRateThrottle


class ViewExportThrottle(UserRateThrottle):
    """FORK: PSR-117 -- how often one person may ask for a work item list export."""

    scope = "view_export"
    rate = "10/minute"
