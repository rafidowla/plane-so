# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from .project.base import (
    ProjectViewSet,
    ProjectIdentifierEndpoint,
    ProjectUserViewsEndpoint,
    ProjectFavoritesViewSet,
    DeployBoardViewSet,
    ProjectArchiveUnarchiveEndpoint,
)

from .project.category import ProjectCategoryEndpoint  # FORK: PSR-123

from .project.invite import (
    UserProjectInvitationsViewset,
    ProjectInvitationsViewset,
    ProjectJoinEndpoint,
)

# FORK: PSR-124
from .project.invite_by_email import (
    ProjectInviteByEmailEndpoint,
    ProjectPendingMembersEndpoint,
    ProjectPendingMemberDetailEndpoint,
    ProjectPendingMemberResendEndpoint,
)

from .project.member import (
    ProjectMemberViewSet,
    ProjectMemberUserEndpoint,
    UserProjectRolesEndpoint,
    ProjectMemberPreferenceEndpoint,
)

from .user.base import (
    UserEndpoint,
    UpdateUserOnBoardedEndpoint,
    UpdateUserTourCompletedEndpoint,
    UserActivityEndpoint,
)


from .base import BaseAPIView, BaseViewSet

from .workspace.base import (
    WorkSpaceViewSet,
    UserWorkSpacesEndpoint,
    WorkSpaceAvailabilityCheckEndpoint,
    UserWorkspaceDashboardEndpoint,
    WorkspaceThemeViewSet,
    ExportWorkspaceUserActivityEndpoint,
)

from .workspace.draft import WorkspaceDraftIssueViewSet

from .workspace.home import WorkspaceHomePreferenceViewSet

# FORK: PSR-125 -- delete confirmation code, deleted workspaces, restore.
from .workspace.lifecycle import (
    WorkspaceDeleteCodeEndpoint,
    DeletedWorkspacesEndpoint,
    WorkspaceRestoreEndpoint,
)
from .workspace.audit_log import WorkspaceAuditLogEndpoint  # FORK: PSR-125
from .workspace.favorite import (
    WorkspaceFavoriteEndpoint,
    WorkspaceFavoriteGroupEndpoint,
)
from .workspace.recent_visit import UserRecentVisitViewSet
from .workspace.user_preference import WorkspaceUserPreferenceViewSet

from .workspace.member import (
    WorkSpaceMemberViewSet,
    WorkspaceMemberUserEndpoint,
    WorkspaceProjectMemberEndpoint,
    WorkspaceMemberUserViewsEndpoint,
    WorkspaceOwnershipTransferEndpoint,  # FORK: PSR-125
)
from .workspace.invite import (
    WorkspaceInvitationsViewset,
    WorkspaceJoinEndpoint,
    UserWorkspaceInvitationsViewSet,
)

# FORK: PSR-124
from .workspace.invite_settings import WorkspaceInviteSettingsEndpoint, WorkspaceInvitationResendEndpoint
from .workspace.label import WorkspaceLabelsEndpoint
from .workspace.state import WorkspaceStatesEndpoint
from .workspace.user import (
    UserLastProjectWithWorkspaceEndpoint,
    WorkspaceUserProfileIssuesEndpoint,
    WorkspaceUserPropertiesEndpoint,
    WorkspaceUserProfileEndpoint,
    WorkspaceUserActivityEndpoint,
    WorkspaceUserProfileStatsEndpoint,
    UserActivityGraphEndpoint,
    UserIssueCompletedGraphEndpoint,
)
from .workspace.estimate import WorkspaceEstimatesEndpoint
from .workspace.module import WorkspaceModulesEndpoint
from .workspace.cycle import WorkspaceCyclesEndpoint
from .workspace.quick_link import QuickLinkViewSet
from .workspace.sticky import WorkspaceStickyViewSet

from .state.base import StateViewSet, IntakeStateEndpoint
from .view.base import (
    WorkspaceViewViewSet,
    WorkspaceViewIssuesViewSet,
    IssueViewViewSet,
    IssueViewFavoriteViewSet,
)
from .cycle.base import (
    CycleViewSet,
    CycleDateCheckEndpoint,
    CycleFavoriteViewSet,
    TransferCycleIssueEndpoint,
    CycleUserPropertiesEndpoint,
    CycleAnalyticsEndpoint,
    CycleProgressEndpoint,
)
from .cycle.issue import CycleIssueViewSet
from .cycle.archive import CycleArchiveUnarchiveEndpoint

from .asset.base import FileAssetEndpoint, UserAssetsEndpoint, FileAssetViewSet
from .asset.v2 import (
    WorkspaceFileAssetEndpoint,
    UserAssetsV2Endpoint,
    StaticFileAssetEndpoint,
    AssetRestoreEndpoint,
    ProjectAssetEndpoint,
    ProjectBulkAssetEndpoint,
    AssetCheckEndpoint,
    DuplicateAssetEndpoint,
    WorkspaceAssetDownloadEndpoint,
    ProjectAssetDownloadEndpoint,
    # FORK: comment-attachments (#18)
    ProjectCommentAssetsEndpoint,
)
from .issue.base import (
    IssueListEndpoint,
    IssueViewSet,
    ProjectUserDisplayPropertyEndpoint,
    BulkDeleteIssuesEndpoint,
    DeletedIssuesListViewSet,
    IssuePaginatedViewSet,
    IssueDetailEndpoint,
    IssueBulkUpdateDateEndpoint,
    IssueMetaEndpoint,
    IssueDetailIdentifierEndpoint,
)

from .issue.activity import IssueActivityEndpoint

# FORK: move-work-item (PSR-91) / draft-project-change (PSR-92)
from .issue.move import WorkItemMovePreviewEndpoint, WorkItemMoveEndpoint, DraftProjectMappingEndpoint

from .issue.archive import IssueArchiveViewSet, BulkArchiveIssuesEndpoint

from .issue.attachment import (
    IssueAttachmentEndpoint,
    # V2
    IssueAttachmentV2Endpoint,
)

from .issue.comment import IssueCommentViewSet, CommentReactionViewSet

from .issue.label import LabelViewSet, BulkCreateIssueLabelsEndpoint

from .issue.link import IssueLinkViewSet

from .issue.relation import IssueRelationViewSet

from .issue.reaction import IssueReactionViewSet

from .issue.sub_issue import SubIssuesEndpoint

from .issue.subscriber import IssueSubscriberViewSet

from .issue.version import IssueVersionEndpoint, WorkItemDescriptionVersionEndpoint

from .module.base import (
    ModuleViewSet,
    ModuleLinkViewSet,
    ModuleFavoriteViewSet,
    ModuleUserPropertiesEndpoint,
)

from .module.issue import ModuleIssueViewSet

from .module.archive import ModuleArchiveUnarchiveEndpoint

from .api import ApiTokenEndpoint

from .page.base import (
    PageViewSet,
    PageFavoriteViewSet,
    PagesDescriptionViewSet,
    PageDuplicateEndpoint,
)
from .page.version import PageVersionEndpoint
from .page.live import PageLiveAccessEndpoint

from .search.base import GlobalSearchEndpoint, SearchEndpoint
from .search.issue import IssueSearchEndpoint


from .external.base import (
    GPTIntegrationEndpoint,
    UnsplashEndpoint,
    WorkspaceGPTIntegrationEndpoint,
)
from .estimate.base import (
    ProjectEstimatePointEndpoint,
    BulkEstimatePointEndpoint,
    EstimatePointEndpoint,
)

from .intake.base import (
    IntakeViewSet,
    IntakeIssueViewSet,
    IntakeWorkItemDescriptionVersionEndpoint,
)

from .analytic.base import (
    AnalyticsEndpoint,
    AnalyticViewViewset,
    SavedAnalyticEndpoint,
    ExportAnalyticsEndpoint,
    DefaultAnalyticsEndpoint,
    ProjectStatsEndpoint,
)

from .analytic.advance import (
    AdvanceAnalyticsEndpoint,
    AdvanceAnalyticsStatsEndpoint,
    AdvanceAnalyticsChartEndpoint,
)

from .analytic.project_analytics import (
    ProjectAdvanceAnalyticsEndpoint,
    ProjectAdvanceAnalyticsStatsEndpoint,
    ProjectAdvanceAnalyticsChartEndpoint,
)

from .notification.base import (
    NotificationViewSet,
    UnreadNotificationEndpoint,
    UserNotificationPreferenceEndpoint,
)

from .exporter.base import ExportIssuesEndpoint, ViewExportEndpoint, WorkspaceViewExportEndpoint


from .webhook.base import (
    WebhookEndpoint,
    WebhookLogsEndpoint,
    WebhookSecretRegenerateEndpoint,
)

from .error_404 import custom_404_view

from .notification.base import MarkAllReadNotificationViewSet
from .user.base import AccountEndpoint, ProfileEndpoint, UserSessionEndpoint

from .timezone.base import TimezoneEndpoint

# FORK: time-tracking
from .time_tracking import (
    ClientViewSet,
    IssueWorklogViewSet,
    WorklogTimerEndpoint,
    WorklogRunningTimerEndpoint,
    TimesheetViewSet,
    ResourceCapacityViewSet,
    TimeReportEndpoint,
    # FORK: time-tracking-v2 — workspace settings + member tracking status
    TimeTrackingSettingsEndpoint,
    TimeTrackingMembersEndpoint,
    TimeTrackingMemberStatusEndpoint,
    # FORK: time-tracking-v2 S2 — workspace timer bar, task picker, live dashboard
    WorkspaceTimerStartEndpoint,
    WorkspaceTimerStopEndpoint,
    WorkspaceTimerConfirmEndpoint,
    TimeMyTasksEndpoint,
    TimeLiveDashboardEndpoint,
    JiraImportStatusesEndpoint,
    JiraImportPreviewEndpoint,
    JiraImportEndpoint,
    JiraImportJobDetailEndpoint,
    # FORK: time-tracking-v2 S3 — requests/approvals and workspace-level manual entries
    TimeEntryRequestEndpoint,
    TimeEntryRequestApproveEndpoint,
    TimeEntryRequestRejectEndpoint,
    TimeEntryRequestWithdrawEndpoint,
    TimeEntryRequestHistoryEndpoint,
    TimeEntryRequestEventsEndpoint,
    TimeEntryEndpoint,
    TimeEntryDetailEndpoint,
    # FORK: time-tracking-v2 S6 — per-work-item time estimates
    IssueTimeEstimateEndpoint,
    # FORK: time-tracking-v2 S5 — Reports v2 + per-member capacity override
    TimeReportV2Endpoint,
    TimeTrackingMemberCapacityEndpoint,
    # FORK: time-tracking-v2 S7 — estimate accuracy report
    EstimateAccuracyEndpoint,
    # FORK: time-tracking-v2 S4 — My timesheet
    TimesheetWeekEndpoint,
    TimesheetPeopleEndpoint,
    # FORK: time-tracking-v2 holidays/leave (PSR-122)
    HolidayCalendarEndpoint,
    HolidayCalendarDetailEndpoint,
    HolidayEndpoint,
    HolidayImportEndpoint,  # FORK: holiday CSV import
    HolidayDetailEndpoint,
    MemberHolidayCalendarEndpoint,
    MemberLeaveEndpoint,
    MemberLeaveDetailEndpoint,
    # FORK: leave requests
    LeaveRequestEndpoint,
    LeaveRequestReviewEndpoint,
    LeaveRequestWithdrawEndpoint,
)
