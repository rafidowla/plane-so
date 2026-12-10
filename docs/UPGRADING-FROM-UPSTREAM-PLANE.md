<!--
Copyright (c) 2023-present Plane Software, Inc. and contributors
SPDX-License-Identifier: AGPL-3.0-only
-->

# Taking a Plane update into this fork

This fork adds features (custom properties, time tracking, Jira import, in-app
attachment preview, Monday theme) on top of upstream Plane
(`makeplane/plane`, default branch `preview`). This is the one-page procedure a
developer follows to pull a new upstream release **without breaking our
additions**.

**Time:** 15–60 min for a routine sync; **multi-day** when upstream ships a
structural refactor (see "2026-09 sync" below — check `git diff --stat` of the
upstream range first, not the commit count). **Do it on a branch, never straight to
production, and always re-test before deploying.**

---

## The one rule that makes this safe

Every edit we made to an **upstream-owned file** is tagged with a `FORK:`
comment. Find them all in seconds:

```bash
grep -rn "FORK:" apps packages --include=*.py --include=*.ts --include=*.tsx
```

> This grep only covers `.py`/`.ts`/`.tsx`. It will **not** find
> `packages/tailwind-config/index.css` (the Monday theme's
> `[data-theme="monday"]` block) or `apps/web/package.json` (the
> `@fontsource-variable/figtree` dependency) — CSS and JSON can't carry a
> `FORK:` comment. Check those two by hand during an upgrade; see the "Monday
> theme" and "i18n" rows in the table below. It also won't find markers in
> `.env`/`.sh`/`.yml` files (`.env.example` ×2, `docker-compose.yml`,
> `deployments/**`) — see the "Large attachments" row. Drop the `--include`
> filters (or add `--include=*.env --include=*.sh --include=*.yml`) to catch
> those too.

Everything else we added lives in **new files** that upstream will never touch
(so they can't conflict): `apps/api/plane/properties/**`,
`apps/web/ce/custom-properties/**`, `apps/web/ce/attachment-preview/**`,
`apps/api/plane/app/views/time_tracking/**`, `apps/web/ce/components/analytics/**`,
plus new route/test/doc files.

> **The `ce/` folder itself is not permanent — upstream can delete it out from
> under us with zero warning.** This actually happened on 2026-07-23: two
> upstream refactors deleted their entire `apps/web/ce/` tree (the historical
> Community-Edition swap-in folder our features are built on) and the
> `@/plane-web/*` tsconfig alias, consolidating everything into
> `apps/web/core/**`. Where upstream had only _moved_ a file we'd modified,
> git's rename-tracking carried our diff over fine. Where upstream _deleted_ a
> render slot outright (not just the file — the import + JSX call at the
> call site too), our feature's UI hookup vanished **silently, with no merge
> conflict reported**, because our side had never touched those exact lines.
> The tsconfig alias and every affected call site had to be manually restored
> and re-marked `FORK:` (see `apps/web/core/store/root.store.ts`,
> `apps/web/core/components/issues/issue-detail/sidebar.tsx`,
> `peek-overview/properties.tsx`, `issue-modal/form.tsx`,
> `issue-layouts/properties/all-properties.tsx`,
> `issue-detail/issue-activity/{activity-comment-root,root}.tsx`).
> **The takeaway for every future upgrade: after resolving Git's own
> conflicts, also diff the merged tree against the pre-merge commit for each
> file in the table below** (`git diff <pre-merge-sha> -- <file>`) to catch
> this "no conflict, but silently broken" class — don't trust silence.

**Conflicts can only happen in the marked files below** (plus the
no-conflict-but-broken class described above). There are ~35 of them,
most edits 1–12 lines. Keep this list handy during a merge:

| Area                                                                       | Marked files                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Custom properties**                                                      | `packages/types/src/settings.ts`, `packages/constants/src/settings/project.ts`, `apps/web/components/settings/project/sidebar/item-icon.tsx`, `apps/web/app/routes/core.ts`, `apps/web/store/root.store.ts` (moved from `ce/store/root.store.ts` — the ce/ subclass was collapsed into `CoreRootStore`, our 3 store fields now live directly in it), `apps/web/components/issues/issue-layouts/spreadsheet/{spreadsheet-header,issue-row}.tsx`, the 4 CE stub files under `apps/web/ce/components/issues/**`, `apps/web/ce/hooks/use-issue-properties.tsx`, `apps/web/components/issues/issue-detail/sidebar.tsx`, `peek-overview/properties.tsx`, `issue-modal/form.tsx`, `issue-layouts/properties/all-properties.tsx` (these 4 re-wire the render slot that upstream's ce/ deletion silently dropped — see the warning above), `apps/api/plane/settings/common.py`, `apps/api/plane/urls.py`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| **Time tracking / Jira**                                                   | `apps/api/plane/app/{serializers,urls,views}/__init__.py`, `apps/api/plane/db/models/__init__.py`, `apps/api/plane/db/models/project.py`, `apps/api/plane/utils/email.py`, `apps/web/components/analytics/tabs.tsx` (moved from `ce/components/analytics/tabs.tsx` — its 4 sibling imports now go through `@/plane-web/*` since those folders stayed in ce/), `apps/web/ce/components/issues/worklog/property/{root,index}.tsx`, `apps/web/ce/components/issues/worklog/activity/{root,worklog-create-button}.tsx`, `apps/web/components/issues/issue-detail/sidebar.tsx`, `peek-overview/properties.tsx`, `issue-activity/{activity-comment-root,root}.tsx` (re-wired render slots), `apps/web/components/project/settings/features-list.tsx` (+ the settings-nav files shared with custom properties), `apps/web/components/sidebar/sidebar-wrapper.tsx` (footer: running-timer indicator replaces the "Community" edition badge — PSR-105), `apps/web/components/navigation/top-navigation-root.tsx` (top-bar timer indicator — PSR-105)                                                                                                                                                                                                                                                                                                                                                                                               |
| **Attachment preview**                                                     | `apps/web/components/issues/attachment/{attachment-list-item,attachment-item-list}.tsx`, `apps/api/plane/app/views/issue/attachment.py`, `apps/api/plane/api/views/asset.py`, `apps/api/plane/app/views/asset/v2.py`, `apps/api/plane/space/views/asset.py` (all three now use upstream's own `SCRIPT_CAPABLE_MIME_TYPES` denylist — see the SVG-XSS note below)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| **Custom dashboards**                                                      | `apps/api/plane/settings/common.py`, `apps/api/plane/urls.py`, `apps/web/store/root.store.ts` (see custom-properties row above), `apps/web/app/routes/core.ts`, `packages/constants/src/workspace.ts`, `apps/web/components/workspace/sidebar/helper.tsx` (moved from `ce/components/workspace/sidebar/helper.tsx` via rename-tracking — survived cleanly) (see `docs/custom-dashboards-design.md` §6 for exact line counts)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **Large attachments**                                                      | `apps/api/plane/license/api/views/instance.py`, `.env.example`, `apps/api/.env.example`, `docker-compose.yml`, `deployments/aio/community/{start.sh,variables.env,README.md}`, `deployments/cli/community/{docker-compose.yml,variables.env}` — the `FILE_SIZE_LIMIT` 200MB default (upstream default 5MB); see [DEPLOYMENT-FILE-SIZE-LIMIT.md](./DEPLOYMENT-FILE-SIZE-LIMIT.md)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| **Create-modal attachments / reply attachments (PSR-88, PSR-104, PSR-76)** | `apps/web/components/issues/issue-modal/{base,form,draft-issue-layout}.tsx` (queue picked files, upload after create, best-effort description-image link — new code in `apps/web/ce/create-modal-attachments/**`, with `vitest` unit tests run by `pnpm --filter web test`), `apps/web/ce/comment-replies/comment-reply-composer.tsx` (paperclip + staged chips, same as top-level comments), `apps/api/plane/app/views/asset/v2.py` (`ProjectBulkAssetEndpoint` may re-home unattached description images uploaded in another project; test: `plane/tests/contract/app/test_bulk_asset_rehome_app.py`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **Monday theme**                                                           | `packages/constants/src/themes.ts`, `apps/web/app/root.tsx` — plus `packages/tailwind-config/index.css` (the `[data-theme="monday"]` block at EOF, after the propel import) and `apps/web/package.json` (the `@fontsource-variable/figtree` dependency), which carry the same feature's changes but can't hold a `FORK:` marker (CSS/JSON)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| **Move work item / draft project (PSR-91/92)**                             | `apps/api/plane/app/urls/{issue,workspace}.py`, `apps/api/plane/app/views/__init__.py`, `apps/api/plane/app/views/issue/base.py` (old-identifier fallback in `IssueDetailIdentifierEndpoint`), `apps/api/plane/app/views/workspace/draft.py`, `apps/api/plane/app/serializers/draft.py` (`project` read-only), `apps/api/plane/api/{urls/work_item,views/__init__}.py`, `apps/web/components/issues/issue-layouts/quick-action-dropdowns/{helper,project-issue,all-issue,cycle-issue,module-issue,issue-detail}.tsx`, `issue-activity/activity/{activity-list.tsx,actions/index.ts}`, `workspace-notifications/notification-card/content.ts`, `browse/[workItem]/page.tsx`, `issue-modal/{form,draft-issue-layout}.tsx`, `store/issue/workspace-draft/issue.store.ts`, `packages/utils/src/work-item/index.ts` — plus `packages/utils/package.json` (vitest `test` script) and `packages/i18n/src/locales/en/work-item.json` (`move_work_item.*`, `draft_project_change.*`), which cannot carry a marker. New files: `apps/api/plane/utils/work_item_{mapping,move}.py`, `apps/api/plane/{app/views/issue/move,api/views/work_item_move}.py`, `apps/web/ce/components/issues/{move-work-item,draft-project-change}/**`. `tests/unit/utils/test_work_item_move_policy.py` fails when upstream adds a new FK to `Issue`/`IssueComment` — classify it in `ISSUE_RELATION_POLICY`. See [move-work-item-design.md](./move-work-item-design.md) |
| **i18n (JSON — no marker possible)**                                       | `packages/i18n/src/locales/en/{common,project-settings}.json` — additive keys under `custom_properties`, `project_settings.features.*`, and `common.custom_dashboard`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |

> The JSON locale files can't carry a `FORK:` comment. They only conflict if
> upstream adds a key with the exact same name, which Git shows as a normal
> conflict — keep both.

> **2026-09 sync (upstream `31853ab2b8..e72bf10fa5`, 85 commits / 3,233 files).**
> What changed underneath us, so the next sync isn't a surprise:
>
> - `@plane/ui` and the in-repo `@plane/propel` were **deleted** — primitives now
>   come from the external `@makeplane/propel` (`@makeplane/propel/components/<name>`,
>   icons from `@makeplane/propel/icons` with `XOutline`/`XFilled` names) and
>   composites from in-repo `@plane/blocks` (toast, `ConfirmDialog`, `Select`,
>   breadcrumb, charts, skeleton…). Every fork file was ported; any new fork UI
>   must use these. `@headlessui/react`, `react-popper`, `react-color`,
>   `react-day-picker`, `framer-motion` and `@blueprintjs` are no longer deps.
> - `apps/web/core/**` was flattened into `apps/web/**` and upstream's `@/*`
>   now points at the app root. We keep our own `"@/plane-web/*": ["./ce/*"]`
>   alias in `apps/web/tsconfig.json` (FORK comment there).
> - `packages/tailwind-config/variables.css` was deleted; design tokens come from
>   `@makeplane/propel/styles`. The Monday theme block now lives at the end of
>   `packages/tailwind-config/index.css`.
> - React 19 / React Router 8; web and admin serve via Caddy instead of nginx
>   (the edge proxy still honours `FILE_SIZE_LIMIT`).
> - MinIO image: upstream's `quay.io/minio/minio` pin stopped allowing anonymous pulls, so the fork
>   briefly used a digest-pinned `cgr.dev/chainguard/minio`. Upstream then moved to
>   `docker.io/pgsty/minio:RELEASE.2026-08-04T00-00-00Z` (#9727); the 2026-10-01 sync adopted that and
>   dropped the fork's workaround, so the compose `image:` lines match upstream again.
> - Gate used: `check:types` for web/admin/space, web `check:lint`, web build,
>   `@plane/blocks` tests, and the full API pytest suite + `makemigrations --check`.

> **2026-10-16 sync (upstream `4605f0078f..4e0e4038a1`, 10 commits, incl.
> SECUR-243 comment/relation project binding and SECUR-247 publish membership).**
>
> - Upstream added `db/0123_remove_apitoken_*` and `db/0124_intakeissue_*` on top
>   of `0122_alter_draftissue_*`, colliding by number with the fork's
>   `0123_jiraimportjob` / `0124_jiraimportjob_with_attachments`. Resolved with the
>   empty merge migration `0127_merge_20261016_1500` (leaves: upstream `0124_intakeissue_*`
>   - fork `0126_merge_20260810_0440`). Expect to need one of these on every sync that
>     adds a `db` migration.
> - `deployments/aio/community/start.sh`: upstream replaced the first-boot
>   `LIVE_SERVER_SECRET_KEY` generation with a required-secrets check
>   (INFRA-1096). Took upstream's version; only the fork's `FILE_SIZE_LIMIT`
>   default line is ours.
>
> **2026-10-23 sync (upstream `4e0e4038a1..490619341f`, 40 commits, 37 security fixes).**
>
> - Migrations: upstream `db/0125_reset_project_deploy_board_identity` (data-only: re-points
>   project deploy boards at their own project, unpublishing duplicates) joined to the fork's
>   `0134_time_holidays_leave` with the empty merge `0135_merge_upstream_2026_10_23`.
> - INFRA-1159 removed `settings.SCRIPT_CAPABLE_MIME_TYPES` (still used by the fork's attachment
>   preview, comment attachments and Jira importer) and made `S3Storage.generate_presigned_url`
>   serve inline only `INLINE_SAFE_MIME_TYPES` (jpeg/png/gif/webp) with a pinned response type.
>   The fork re-adds `SCRIPT_CAPABLE_MIME_TYPES` (FORK) and adds
>   `ATTACHMENT_PREVIEW_INLINE_MIME_TYPES` (images, PDF, text, audio/video) passed through the new
>   `inline_mime_types=` kwarg by the in-app preview endpoints only; everything else follows upstream.
> - v1 API guest access (WEB-9423/INFRA-1180): upstream's `guest_cannot_view_issue` → **404**
>   replaces the fork's `issue_view_denied` → 403 on v1 work-item, link, comment, activity,
>   attachment, relation, cycle/module-issue and intake reads. Name clash: upstream's
>   `api.views.issue.is_restricted_guest(user_id, project_id, slug)` vs the fork's
>   `guest_access.is_restricted_guest(user, project_id)` — don't import both into one module.
> - Workspace profile/stats (`app/views/workspace/user.py`): upstream's `_visible_issues_q`
>   (requires active project membership) subsumes the fork's `guest_visible_issues_q` /
>   `guest_active_project_q` there.
> - Draft PATCH (PSR-92): upstream requires `can_write_project` on the draft's project; the fork's
>   project-move path now also requires it on the target (guests of the target can no longer
>   re-target), and draft-to-issue validates cycle/modules against the target after re-mapping.
> - Upstream tests that assert the opposite of a stricter fork rule were edited with a FORK comment,
>   not the code: guests deleting their own work item / intake item (fork: 403, PSR-119) and
>   workspace guests reading default analytics (fork: 403); the draft state-validation test sends
>   its foreign state without a `project_id` (which would trigger a PSR-92 move).
> - Deploy-time: Redis TLS verification is on by default (`REDIS_SSL_CERT_REQS`), object-storage
>   credentials no longer default to `access-key`/`secret-key` in settings, cookies become
>   `Secure` when `WEB_URL` is https, and cookie-authenticated writes must come from a Plane origin.
>
> **2026-10-27 sync (upstream `490619341f..a9e70360c5`, 15 commits, incl. Tiptap/Hocuspocus v3).**
>
> - No new upstream DB migrations, so no merge migration this time.
> - Tiptap v3 (WIKI-1268, `b4b48c95da`): `y-prosemirror` → `@tiptap/y-tiptap` (same function
>   names), and `@tiptap/html`'s default entry now needs a browser `window`. The fork's PSR-86
>   `helpers/yjs-replace.ts` runs in `apps/live`, so it imports `generateJSON` from
>   `@tiptap/html/server` (happy-dom) and is exported from `@plane/editor/server`, **not** the
>   package root. `generateTitleProsemirrorJson` in `document-codecs.ts` is exported (FORK) for it.
> - Zod 4: `ZodError.errors` is gone — use `.issues` (`apps/live` page-content controller).
> - INFRA-772 made `created_by` read-only on the v1 issue serializer. The fork keeps PSR-119's
>   Admin-only re-attribution: the v1 PATCH validates `created_by` (workspace Admin + existing
>   user) and applies it after `serializer.save()`; create/link/comment keep `audit_created_by`.
> - INFRA-496 added a BaseViewSet guard that 405s routed actions served by DRF's built-in
>   handlers. The fork already implements permission-checked `update`/`retrieve`/`partial_update`
>   on those viewsets (`# FORK: put-permission`), so the 17 matching entries were removed from
>   `GUARD_REJECTED_ROUTES` in `test_routed_action_authorization.py` (comment explains why).
> - Smoke-tested by hand: page typing/markdown/reload, PSR-86 replace into an open page (no
>   duplication), public-board voting, time tracking (+ project flag off hides it), custom
>   property, attachment upload + preview, Jira sample preview, Monday theme.
> - Pre-existing, not from this sync: `expand=issue_attachments` (`app/serializers/base.py`) does
>   not filter `is_uploaded=True`, so a failed upload stays listed on the work item.
>
> **2026-12-10 sync (upstream `18bdefae33..e9deb37b94`, 56 commits, ~25 security fixes).**
>
> - 16 conflicted files, all resolved keep-both / stricter-wins. FORK marker count unchanged
>   (1707 across 584 files, per file identical to the pre-merge commit); no render slot was silently dropped.
> - Proof-of-email invites (#10305, #10518): `can_claim_invites_by_email(user)` (= `is_email_verified`)
>   now lives in `authentication/utils/workspace_project_join.py` and gates listing/accepting your own
>   invitations (`UserWorkspaceInvitationsViewSet`) and the sign-in auto-join. The fork's PSR-124
>   pending/expiry filters and `@transaction.atomic` sit on top of it. The token-based join
>   (`WorkspaceJoinEndpoint`) is its own proof, so PSR-124 auto-invites cannot bypass the check.
> - Sign-up with `ENABLE_SIGNUP=0` (`adapter/base.py`) now needs BOTH the fork's pending, non-expired
>   invitation AND upstream's `__is_proven_invitee` (magic code/OAuth, or the invite token for a password
>   sign-up).
> - Invite endpoints: upstream caps removal of an invitation at the requester's role and returns the
>   role-aware (token-free for non-admins) serializer; kept alongside PSR-124 spot removal and PSR-125 audit.
> - `ProjectBulkAssetEndpoint`: upstream's cross-project guard (assets already owned by an issue, comment
>   or page cannot be re-homed) is applied after the fork's PSR-104 unattached-description-image branch.
> - `LIVE_SERVER_SECRET_KEY` default is now `None` (was the fork's `""`); both mean "not configured".
> - `analytics_plot.py` now uses `estimate_value_as_float`; keep `Q` (fork guest scope), no `FloatField`/`Cast`.
> - Web: #10440 changed the attachment list item to show the stored file name as-is (it already includes
>   the extension), so the fork's `${name}.${ext}` label was dropped.
> - Trap: the husky pre-commit (`oxlint --deny-warnings`) fails on this merge because of 3 warnings in
>   upstream-authored, untouched files (`list-layout-loader.tsx`, `auth-forms/form-root.tsx`); it cannot
>   pass without editing upstream code or bypassing the hook.

---

## Procedure

Do this on the **`preview`** branch — there is only one branch, it carries
every fork feature including the Monday theme.

```bash
# 0. One-time: make sure upstream is a remote
git remote get-url origin || git remote add origin https://github.com/makeplane/plane.git

# 1. Fetch the latest upstream
git fetch origin

# 2. Branch off our current preview so nothing is at risk
git checkout preview
git checkout -b upgrade/$(date +%Y-%m-%d)

# 3. Merge upstream in
git merge origin/preview
```

**If Git reports conflicts:** they will only be in the marked files above.
For each one (and see the ce/-deletion warning above for the silent,
no-conflict-reported class that needs a manual diff check instead):

```bash
git diff --name-only --diff-filter=U        # list conflicted files
grep -n "FORK:" <file>                       # find our addition inside it
```

Keep **both** sides: upstream's new code **and** the line(s) tagged `FORK:`.
Our additions are almost always independent (a new import, a new list entry, a
new route), so "keep both" is nearly always correct. Then:

```bash
git add <resolved-files>
git merge --continue
```

```bash
# 4. Reinstall deps (upstream may have changed package versions)
pnpm install

# 5. Apply DB migrations
docker exec -i -e DJANGO_SETTINGS_MODULE=plane.settings.local <api-container> \
  python manage.py migrate

# 6. Build gates — both MUST be clean before you trust the merge
docker exec -i -e DJANGO_SETTINGS_MODULE=plane.settings.local <api-container> \
  python manage.py check
pnpm turbo run check:types --filter=web

# 7. Run our test suites
docker exec -i -e DJANGO_SETTINGS_MODULE=plane.settings.local <api-container> \
  python -m pytest plane/tests/contract/app/ --create-db -q
```

> **Migration numbering — one real trap.** `plane.properties` and
> `plane.dashboards` are separate Django apps, each pinned to upstream's
> `db.0121_alter_estimate_type` (see their `0001_initial.py` dependencies) —
> they cannot clash with a future upstream `db` migration.
>
> Time tracking / Jira are different: their migrations (`db/0122-0124`) live
> **inside the shared `db` app's own numbered chain**, not a separate app. If
> upstream adds its own `db/0122_*` (or later) after this fork branched, `migrate`
> will report two migrations claiming the same number. Resolve with
> `python manage.py makemigrations --merge` (Django will generate a merge
> migration), or manually renumber ours past upstream's latest — check
> `python manage.py showmigrations db` first to see where the fork's and
> upstream's migrations actually landed relative to each other.

---

## Smoke test (do this before deploying — the automated checks don't cover UI)

Open a work item and confirm our additions still render:

1. **Custom properties** — Settings → Features → Custom Properties toggles; a
   Status column shows in the spreadsheet.
2. **Time tracking** — the worklog widget on a work item; Analytics → Time /
   Timesheets / Clients / Imports tabs load.
3. **Attachment preview** — click an image/PDF attachment → it opens in the
   in-app viewer.
4. **Jira import** — Analytics → Imports runs a preview.
5. **Monday theme** — selectable from the theme picker like any other theme,
   and applies correctly.
6. **Flag-off safety** — turn a project's custom-properties feature off; the
   spreadsheet/cards look exactly like stock Plane.

---

> **SVG/script stored-XSS — likely to recur.** On 2026-07-23 upstream shipped
> its own fix for the exact same inline-attachment stored-XSS class this fork
> had already patched independently, in the exact same 3 endpoints
> (`GenericAssetEndpoint`, `StaticFileAssetEndpoint`, `EntityAssetEndpoint`).
> Upstream's version (`settings.SCRIPT_CAPABLE_MIME_TYPES`) was adopted since
> it's broader (SVG + JS + HTML + XML, not just SVG) and normalizes the MIME
> type before checking (strips params, lowercases) — closing a bypass our
> own fix didn't. If this shows up again as a conflict, prefer upstream's
> version and just double-check `apps/api/plane/app/views/issue/attachment.py`
> (upstream doesn't own this endpoint, so it never gets fixed for free) is
> using the same constant with the same normalization.

## Finishing up

There is only one branch now — `preview` carries every fork feature,
including the Monday theme (a normal, user-selectable entry in the theme
picker, not a build-time flag). Nothing to fast-forward into a second branch.

```bash
# Merge the verified upgrade back into preview
git checkout preview && git merge upgrade/<date>

# Push
git push fork preview
```

## When upstream changes the _same_ code we did

Rare, but the honest failure mode. If upstream rewrites, say, the attachment
list item or the analytics tabs in the same spot as our `FORK:` line, Git
conflicts and you re-apply our small change against their new structure by hand
(the `FORK:` comment tells you exactly what to re-add). Because our edits are
minimal and clearly marked, this is a few-minutes fix per file, not a rewrite —
that is the whole point of the marker discipline.

## Silent breakages seen in past syncs (check these even when Git is clean)

From the 2026-11-19 sync of upstream `18bdefae33` (the Propel design-system
rewrite). None of these produced a merge conflict:

- **Fresh worktree type-check** needs the turbo build of the shared packages
  plus route typegen first, or `tsc` reports hundreds of bogus errors.
- **Component / dependency removals:** upstream dropped `lucide-react` from
  `apps/web/package.json`, but fork files (`ce/`, time tracking, settings
  sidebars, comments) still import it — keep the dependency when resolving.
  Upstream also removed `EmptySpace`/`EmptySpaceItem`; the PSR-124
  expired-invite page was rebuilt on `EmptyStateDetailed`.
- **Imports lost in auto-merged hunks:** `analytics/[tabId]` lost the
  `useEffect`/`useRouter` imports for the time-tracking redirects, and
  `api/views/project.py` lost its `Q` import (500 on the project summary
  endpoint). Run `tsc` and the API suite before trusting a clean merge.
- **`can_bind_asset` vs PSR-104 drafts:** upstream validated the caller's own
  draft id as an issue, so editor images in a draft were never linked. Our
  `asset/v2.py` validates it as `draft_issue_id` when it is the caller's own
  draft in that workspace/project; everything else stays an issue check.
- **Super Admin constraint vs new upstream tests:** upstream tests that demote
  the fixture's workspace creator must also clear `is_super_admin` (fork
  constraint `workspace_member_super_admin_is_active_admin`).
- **API tests need `test-mq` up** (`docker compose -p <name> -f
docker-compose-test.yml up -d test-mq`) before running pytest.
- **Comment `parent` vs INFRA-1208:** upstream's `COMMENT_WRITABLE_FIELDS`
  allowlist drops `parent`, which flattened every thread reply (comment-threads
  #26). The create view re-reads `parent` and keeps it only when it names a
  comment on the same work item; any other value is ignored, per upstream's
  `test_create_ignores_system_fields`.

## Deployment settings (not code — carry these across any upgrade)

These live in your server's environment, not in git, so they must be
re-checked on each deploy:

- `FILE_SIZE_LIMIT=209715200` — 200 MB uploads + Jira migration. Our fork
  already defaults to this, but an upgrade will **not** change a value already
  set in your server's `.env`, and upstream's own default is 5 MB — so re-check
  it after every merge. Must be set for the **worker** too, not just the api:
  see [DEPLOYMENT-FILE-SIZE-LIMIT.md](./DEPLOYMENT-FILE-SIZE-LIMIT.md)
- `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` /
  `EMAIL_FROM` — SMTP, for notification + invitation emails (or set them in
  God Mode → Email)
- `CUSTOM_PROPERTIES_ENABLED` — the custom-properties instance kill switch.
  On by default as of 2026-07-26 (no env var needed for a new deployment);
  only set this to `0` if you want to opt an instance out
