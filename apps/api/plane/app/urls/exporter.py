# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.app.views import ExportIssuesEndpoint, ViewExportEndpoint


urlpatterns = [
    path(
        "workspaces/<str:slug>/export-issues/",
        ExportIssuesEndpoint.as_view(),
        name="export-issues",
    ),
    # FORK: PSR-117 -- export a work item list as shown on screen
    path(
        "workspaces/<str:slug>/projects/<uuid:project_id>/export-work-items/",
        ViewExportEndpoint.as_view(),
        name="export-work-items",
    ),
]
