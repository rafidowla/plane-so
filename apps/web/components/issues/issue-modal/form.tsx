// oxlint-disable promise/always-return
// oxlint-disable no-shadow
// oxlint-disable jsx_a11y/prefer-tag-over-role
/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import React, { useState, useRef, useEffect } from "react";
import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { FormProvider, useForm } from "react-hook-form";
// editor
import { ETabIndices, DEFAULT_WORK_ITEM_FORM_VALUES } from "@plane/constants";
import type { EditorRefApi } from "@plane/editor";
// i18n
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import {
  DialogActions,
  DialogBody,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { setToast } from "@plane/blocks/toast";
import type { TIssue, TWorkspaceDraftIssue } from "@plane/types";
// hooks
import { Switch } from "@makeplane/propel/components/switch";
import {
  convertWorkItemDataToSearchResponse,
  getUpdateFormDataForReset,
  getChangedIssuefields,
  getTabIndex,
} from "@plane/utils";
// components
import {
  IssueDefaultProperties,
  IssueDescriptionEditor,
  IssueParentTag,
  IssueProjectSelect,
  IssueTitleInput,
} from "@/components/issues/issue-modal/components";
// helpers
// hooks
import { useIssueModal } from "@/hooks/context/use-issue-modal";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useWorkspaceDraftIssues } from "@/hooks/store/workspace-draft";
import { usePlatformOS } from "@/hooks/use-platform-os";
import { useProjectIssueProperties } from "@/hooks/use-project-issue-properties";
// FORK: custom-properties
import { WorkItemModalAdditionalProperties } from "@/plane-web/components/issues/issue-modal/modal-additional-properties";
// FORK: custom-properties — Task Type chip in the create-modal header (improvement #20)
import { TaskTypeHeaderSelect } from "@/plane-web/custom-properties";
// FORK: create-modal-attachments (PSR-88)
import { PendingAttachmentsField } from "@/plane-web/create-modal-attachments";
import type { TPendingAttachmentQueue } from "@/plane-web/create-modal-attachments";
// FORK: PSR-139
import { getCreateMoreResetValues } from "@/plane-web/create-more/create-more-values";
// FORK: guest-access (PSR-119)
import { useGuestWorkItemAccess } from "@/plane-web/guest-access";
// FORK: draft-project-change (PSR-92)
import { DraftProjectChangeNotice, useDraftProjectChange } from "@/plane-web/components/issues/draft-project-change";

export interface IssueFormProps {
  data?: Partial<TIssue>;
  issueTitleRef: React.MutableRefObject<HTMLInputElement | null>;
  isCreateMoreToggleEnabled: boolean;
  onAssetUpload: (assetId: string) => void;
  // FORK: create-modal-attachments (PSR-88, PSR-104)
  /** files picked before the work item exists; omitted when editing or saving drafts */
  attachmentQueue?: TPendingAttachmentQueue;
  /** links editor images uploaded while composing to the entity that was just saved */
  onLinkDescriptionAssets?: (
    entity: { id?: string; project_id?: string | null } | undefined,
    descriptionHtml: string | null | undefined
  ) => Promise<void>;
  onCreateMoreToggleChange: (value: boolean) => void;
  onChange?: (formData: Partial<TIssue> | null) => void;
  onClose: () => void;
  onSubmit: (values: Partial<TIssue>, is_draft_issue?: boolean) => Promise<void>;
  projectId: string;
  isDraft: boolean;
  moveToIssue?: boolean;
  modalTitle?: string;
  primaryButtonText?: {
    default: string;
    loading: string;
  };
  isDuplicateModalOpen: boolean;
  handleDuplicateIssueModal: (isOpen: boolean) => void;
  handleDraftAndClose?: () => void;
  isProjectSelectionDisabled?: boolean;
  showActionButtons?: boolean;
  dataResetProperties?: any[];
}

export const IssueFormRoot = observer(function IssueFormRoot(props: IssueFormProps) {
  const { t } = useTranslation();
  const {
    data,
    issueTitleRef,
    onAssetUpload,
    attachmentQueue,
    onChange,
    onClose,
    onSubmit,
    projectId: defaultProjectId,
    isCreateMoreToggleEnabled,
    onCreateMoreToggleChange,
    isDraft,
    moveToIssue = false,
    modalTitle = `${data?.id ? t("update") : isDraft ? t("create_a_draft") : t("create_new_issue")}`,
    primaryButtonText = {
      default: `${data?.id ? t("update") : isDraft ? t("save_to_drafts") : t("save")}`,
      loading: `${data?.id ? t("updating") : t("saving")}`,
    },
    isProjectSelectionDisabled = false,
    showActionButtons = true,
    dataResetProperties = [],
  } = props;

  // states
  const [gptAssistantModal, setGptAssistantModal] = useState(false);
  const [isMoving, setIsMoving] = useState<boolean>(false);

  // refs
  const editorRef = useRef<EditorRefApi>(null);
  const submitBtnRef = useRef<HTMLButtonElement | null>(null);
  const formRef = useRef<HTMLFormElement | null>(null);
  const modalContainerRef = useRef<HTMLDivElement | null>(null);

  // router
  const { workspaceSlug, projectId: routeProjectId } = useParams();

  // store hooks
  const { getProjectById } = useProject();
  const {
    workItemTemplateId,
    isApplyingTemplate,
    selectedParentIssue,
    setWorkItemTemplateId,
    setSelectedParentIssue,
    getIssueTypeIdOnProjectChange,
    handlePropertyValuesValidation,
    handleCreateUpdatePropertyValues,
    handleTemplateChange,
  } = useIssueModal();
  const { isMobile } = usePlatformOS();
  const { moveIssue } = useWorkspaceDraftIssues();

  const {
    issue: { getIssueById },
  } = useIssueDetail();
  const { fetchCycles } = useProjectIssueProperties();
  const { getStateById } = useProjectState();

  // form info
  const methods = useForm<TIssue>({
    defaultValues: { ...DEFAULT_WORK_ITEM_FORM_VALUES, project_id: defaultProjectId, ...data },
    reValidateMode: "onChange",
  });
  const {
    formState,
    formState: { isDirty, isSubmitting, dirtyFields },
    handleSubmit,
    reset,
    watch,
    control,
    getValues,
    setValue,
  } = methods;

  const projectId = watch("project_id");

  // FORK: guest-access (PSR-119) — in a project where the user is a Guest the form offers title, description,
  // priority, labels and attachments only (the project can be switched in the form, so this follows the selection)
  const { isGuest } = useGuestWorkItemAccess(workspaceSlug?.toString(), projectId);

  // FORK: draft-project-change (PSR-92) — switching a draft's project re-maps its fields instead of wiping them
  const previousProjectIdRef = useRef<string | null | undefined>(projectId);
  const {
    mapDraftToProject,
    notice: draftProjectChangeNotice,
    dismissNotice: dismissDraftProjectChangeNotice,
    isMapping: isMappingDraftProject,
  } = useDraftProjectChange({
    workspaceSlug: workspaceSlug?.toString() ?? "",
    getValues,
    setValue,
    getIssueTypeIdOnProjectChange,
    setSelectedParentIssue,
    // the mapping call failed: fall back to the upstream behaviour (keep name/description/priority/dates only)
    onMappingFailed: (targetProjectId) => reset(getUpdateFormDataForReset(targetProjectId, getValues())),
  });

  const isDisabled = isSubmitting || isApplyingTemplate || isMappingDraftProject;

  const { getIndex } = getTabIndex(ETabIndices.ISSUE_FORM, isMobile);

  //reset few fields on projectId change
  useEffect(() => {
    // FORK: draft-project-change (PSR-92)
    const previousProjectId = previousProjectIdRef.current;
    previousProjectIdRef.current = projectId;
    if (isDraft && !workItemTemplateId && previousProjectId && projectId && previousProjectId !== projectId) {
      // drafts keep what can be kept (state, labels, assignees, ...) — see useDraftProjectChange
      void mapDraftToProject(previousProjectId, projectId);
    } else if (isDirty) {
      if (workItemTemplateId) {
        // reset work item template id
        setWorkItemTemplateId(null);
        reset({ ...DEFAULT_WORK_ITEM_FORM_VALUES, project_id: projectId });
        editorRef.current?.clearEditor();
      } else {
        reset(getUpdateFormDataForReset(projectId, getValues()));
      }
    }
    if (projectId && routeProjectId !== projectId) fetchCycles(workspaceSlug?.toString(), projectId);

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  // Reset form when data prop changes
  useEffect(() => {
    if (data) {
      reset({ ...DEFAULT_WORK_ITEM_FORM_VALUES, project_id: projectId, ...data });
      // FORK: draft-project-change (PSR-92) — a reset to other data is not a project switch by the person
      previousProjectIdRef.current = data.project_id ?? projectId;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...dataResetProperties]);

  // Update the issue type id when the project id changes
  useEffect(() => {
    const issueTypeId = watch("type_id");

    // if issue type id is present or project not available, return
    if (issueTypeId || !projectId) return;

    // get issue type id on project change
    const issueTypeIdOnProjectChange = getIssueTypeIdOnProjectChange(projectId);
    if (issueTypeIdOnProjectChange) setValue("type_id", issueTypeIdOnProjectChange, { shouldValidate: true });

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, projectId]);

  useEffect(() => {
    if (workItemTemplateId && editorRef.current) {
      handleTemplateChange({
        workspaceSlug: workspaceSlug?.toString(),
        reset,
        editorRef,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workItemTemplateId]);

  const handleFormSubmit = async (formData: Partial<TIssue>, is_draft_issue = false) => {
    // Check if the editor is ready to discard
    if (!editorRef.current?.isEditorReadyToDiscard()) {
      setToast({
        type: "error",
        title: t("error"),
        message: t("editor_is_not_ready_to_discard_changes"),
      });
      return;
    }

    // check for required properties validation
    // FORK: guest-access (PSR-119) — guests cannot fill custom properties, so they are not validated for them
    if (
      !isGuest &&
      !handlePropertyValuesValidation({
        projectId: projectId,
        workspaceSlug: workspaceSlug?.toString(),
        watch: watch,
      })
    )
      return;

    const submitData = !data?.id
      ? formData
      : {
          ...getChangedIssuefields(formData, dirtyFields as { [key: string]: boolean | undefined }),
          project_id: getValues<"project_id">("project_id"),
          id: data.id,
          description_html: formData.description_html ?? "<p></p>",
          type_id: getValues<"type_id">("type_id"),
        };

    // this condition helps to move the issues from draft to project issues
    if (formData.hasOwnProperty("is_draft")) submitData.is_draft = formData.is_draft;

    // FORK: PSR-139 — snapshot before onSubmit: the parent re-renders with new `data` while saving
    const createMoreValues = !data?.id && isCreateMoreToggleEnabled ? getValues() : undefined;
    await onSubmit(submitData, is_draft_issue)
      .then(() => {
        setGptAssistantModal(false);
        if (isCreateMoreToggleEnabled && workItemTemplateId) {
          handleTemplateChange({
            workspaceSlug: workspaceSlug?.toString(),
            reset,
            editorRef,
          });
        } else {
          reset({
            ...(createMoreValues
              ? // FORK: PSR-139 — keep the chosen properties, clear only title and description
                getCreateMoreResetValues(createMoreValues, data, DEFAULT_WORK_ITEM_FORM_VALUES)
              : {
                  ...DEFAULT_WORK_ITEM_FORM_VALUES,
                  project_id: getValues<"project_id">("project_id"),
                  type_id: getValues<"type_id">("type_id"),
                  description_html: data?.description_html ?? "<p></p>",
                }),
          });
          editorRef?.current?.clearEditor();
        }
      })
      .catch((error) => {
        console.error(error);
      });
  };

  const handleMoveToProjects = async () => {
    if (!data?.id || !data?.project_id || !data) return;
    setIsMoving(true);
    try {
      await handleCreateUpdatePropertyValues({
        issueId: data.id,
        issueTypeId: data.type_id,
        projectId: data.project_id,
        workspaceSlug: workspaceSlug?.toString(),
        isDraft: true,
      });

      await moveIssue(workspaceSlug.toString(), data.id, {
        ...data,
        ...getValues(),
      } as TWorkspaceDraftIssue);
    } catch {
      setToast({
        type: "error",
        title: "Error!",
        message: "Failed to move work item to project. Please try again.",
      });
    } finally {
      setIsMoving(false);
    }
  };

  const condition =
    (watch("name") && watch("name") !== "") || (watch("description_html") && watch("description_html") !== "<p></p>");

  const handleFormChange = () => {
    if (!onChange) return;

    if (isDirty && condition) onChange(watch());
    else onChange(null);
  };

  // executing this useEffect when the parent_id coming from the component prop
  useEffect(() => {
    const parentId = watch("parent_id") || undefined;
    if (!parentId) return;
    if (parentId === selectedParentIssue?.id || selectedParentIssue) return;

    const issue = getIssueById(parentId);
    if (!issue) return;

    const projectDetails = getProjectById(issue.project_id);
    if (!projectDetails) return;

    const stateDetails = getStateById(issue.state_id);

    setSelectedParentIssue(
      convertWorkItemDataToSearchResponse(workspaceSlug?.toString(), issue, projectDetails, stateDetails)
    );
    // oxlint-disable-next-line eslint-plugin-react-hooks/exhaustive-deps
  }, [watch, getIssueById, getProjectById, selectedParentIssue, getStateById]);

  // executing this useEffect when isDirty changes
  useEffect(() => {
    if (!onChange) return;

    if (isDirty && condition) onChange(watch());
    else onChange(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isDirty]);

  useEffect(() => {
    const formElement = formRef?.current;
    const modalElement = modalContainerRef?.current;

    if (!formElement || !modalElement) return;

    const resizeObserver = new ResizeObserver(() => {
      modalElement.style.maxHeight = `${formElement?.offsetHeight}px`;
    });

    resizeObserver.observe(formElement);

    return () => {
      resizeObserver.disconnect();
    };
  }, [formRef, modalContainerRef]);

  return (
    <FormProvider {...methods}>
      {/* The form relays DialogContent's max-height into Main/Body: the description scrolls in
          DialogBody, default properties stay pinned in Main and buttons live in DialogActions. */}
      <div className="flex min-h-0 flex-1 gap-2 bg-transparent">
        <form
          ref={formRef}
          onSubmit={handleSubmit((data) => handleFormSubmit(data))}
          className="flex min-h-0 w-full flex-1 flex-col"
        >
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{modalTitle}</DialogTitle>
              </DialogHeading>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-x-1">
                  <IssueProjectSelect
                    control={control}
                    // FORK: draft-project-change (PSR-92) — an existing draft may be re-targeted; posted items may not
                    disabled={(!!data?.id && !isDraft) || !!data?.sourceIssueId || isProjectSelectionDisabled}
                    handleFormChange={handleFormChange}
                  />
                  {/* FORK: custom-properties — Task Type next to the project selector (improvement #20) */}
                  {!isGuest && !data?.id && !data?.sourceIssueId && (
                    <TaskTypeHeaderSelect
                      workspaceSlug={workspaceSlug?.toString()}
                      projectId={projectId ?? null}
                      disabled={false}
                    />
                  )}
                </div>
              </div>
              {/* FORK: draft-project-change (PSR-92) */}
              <DraftProjectChangeNotice notice={draftProjectChangeNotice} onDismiss={dismissDraftProjectChangeNotice} />
              {!isGuest && watch("parent_id") && selectedParentIssue && (
                <IssueParentTag
                  control={control}
                  selectedParentIssue={selectedParentIssue}
                  handleFormChange={handleFormChange}
                  setSelectedParentIssue={setSelectedParentIssue}
                />
              )}
            </DialogHeader>
            {/* Full-width field: outside the header, so it clears the header's close-button end padding and
                lines up with the description below. */}
            <IssueTitleInput
              control={control}
              issueTitleRef={issueTitleRef}
              formState={formState}
              handleFormChange={handleFormChange}
            />
            {/* `-mr-1.5` lets the body reach the title's end edge: the scrollport's x-clip otherwise leaves it a few px short. */}
            <DialogBody tabIndex={0} render={<div className="vertical-scrollbar -mr-1.5 scrollbar-sm" />}>
              <IssueDescriptionEditor
                control={control}
                isDraft={isDraft}
                issueName={watch("name")}
                issueId={data?.id}
                descriptionHtmlData={data?.description_html}
                editorRef={editorRef}
                submitBtnRef={submitBtnRef}
                gptAssistantModal={gptAssistantModal}
                workspaceSlug={workspaceSlug?.toString()}
                projectId={projectId}
                handleFormChange={handleFormChange}
                handleDescriptionHTMLDataChange={(description_html) =>
                  setValue<"description_html">("description_html", description_html)
                }
                setGptAssistantModal={setGptAssistantModal}
                handleGptAssistantClose={() => reset(getValues())}
                onAssetUpload={onAssetUpload}
                onClose={onClose}
              />
              {/* FORK: create-modal-attachments (PSR-88) — queued here, uploaded after create (not for drafts) */}
              {attachmentQueue && !isDraft && !data?.id && (
                <PendingAttachmentsField queue={attachmentQueue} disabled={isSubmitting} />
              )}
              {/* FORK: custom-properties — upstream dropped this render slot with its ce/ tree.
                  FORK: guest-access (PSR-119) — hidden for guests (custom properties are team-only) */}
              {!isGuest && (
                <WorkItemModalAdditionalProperties
                  isDraft={isDraft}
                  workItemId={data?.id ?? data?.sourceIssueId}
                  projectId={projectId}
                  workspaceSlug={workspaceSlug?.toString()}
                />
              )}
            </DialogBody>
            <div className="shrink-0">
              <IssueDefaultProperties
                control={control}
                id={data?.id}
                projectId={projectId}
                workspaceSlug={workspaceSlug?.toString()}
                selectedParentIssue={selectedParentIssue}
                startDate={watch("start_date")}
                targetDate={watch("target_date")}
                parentId={watch("parent_id")}
                isDraft={isDraft}
                isGuest={isGuest} // FORK: guest-access (PSR-119)
                handleFormChange={handleFormChange}
                setSelectedParentIssue={setSelectedParentIssue}
              />
            </div>
          </DialogMain>
          {showActionButtons && (
            <DialogActions>
              {!data?.id && (
                <label className="inline-flex cursor-pointer items-center gap-1.5" tabIndex={getIndex("create_more")}>
                  <Switch
                    size="sm"
                    checked={isCreateMoreToggleEnabled}
                    onCheckedChange={(checked) => onCreateMoreToggleChange(checked)}
                    aria-label={t("create_more")}
                  />
                  <span className="text-caption-sm-regular">{t("create_more")}</span>
                </label>
              )}
              <div tabIndex={getIndex("discard_button")}>
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  onClick={() => {
                    if (editorRef.current?.isEditorReadyToDiscard()) {
                      onClose();
                    } else {
                      setToast({
                        type: "error",
                        title: "Error!",
                        message: "Editor is still processing changes. Please wait before proceeding.",
                      });
                    }
                  }}
                  label={t("discard")}
                />
              </div>
              <div tabIndex={isDraft ? getIndex("submit_button") : getIndex("draft_button")}>
                <Button
                  variant={moveToIssue ? "secondary" : "primary"}
                  size="md"
                  stretch="auto"
                  type="submit"
                  ref={submitBtnRef}
                  loading={isSubmitting}
                  disabled={isDisabled}
                  label={isSubmitting ? primaryButtonText.loading : primaryButtonText.default}
                />
              </div>
              {moveToIssue && (
                <Button
                  variant="primary"
                  type="button"
                  loading={isMoving}
                  onClick={handleMoveToProjects}
                  disabled={isMoving}
                  size="md"
                  stretch="auto"
                  label={t("add_to_project")}
                />
              )}
            </DialogActions>
          )}
        </form>
      </div>
    </FormProvider>
  );
});
