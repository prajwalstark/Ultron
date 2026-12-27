import { useRef, useState } from "react";
import { useNavigate } from "react-router";
import { create } from "zustand";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import { useAgents } from "../lib/hooks";
import { AttachButton, AttachmentList, useUploads } from "../ui/attachments";
import { Button } from "../ui/button";
import { Dialog } from "../ui/dialog";
import { ErrorText, SelectField, TextArea } from "../ui/field";

interface NewTaskState {
  open: boolean;
  agentId: string;
  text: string;
  show: (preset?: { agentId?: string; text?: string }) => void;
  hide: () => void;
}

/** Opens the dialog from anywhere. What was typed stays when the dialog is closed by accident. */
export const useNewTask = create<NewTaskState>((set) => ({
  open: false,
  agentId: "",
  text: "",
  show: (preset) =>
    set((state) => ({
      open: true,
      agentId: preset?.agentId ?? state.agentId,
      text: preset?.text ?? state.text,
    })),
  hide: () => set({ open: false }),
}));

export function NewTask() {
  const { agentId, text, hide } = useNewTask();
  const { agents } = useAgents();
  const projects = useGet("GET /projects");
  const [projectId, setProjectId] = useState("");
  const uploads = useUploads();
  const navigate = useNavigate();
  const startNow = useRef(true);
  const chosen = agents.find((a) => a.id === agentId) ?? agents.find((a) => !a.paused);
  const create = useAct("POST /tasks", {
    quiet: true,
    onSuccess: (task) => {
      useNewTask.setState({ open: false, text: "", agentId: "" });
      void navigate(`/tasks/${task.id}`);
    },
  });
  const error = create.error;
  const submit = (start: boolean) => {
    startNow.current = start;
    create.mutate({
      body: {
        description: text,
        agent_id: chosen?.id ?? null,
        project_id: projectId || null,
        attachment_ids: uploads.ready,
        start,
      },
    });
  };
  return (
    <Dialog
      open
      onClose={hide}
      title="New task"
      description="Describe the result you want. The teammate plans the steps and reports back."
      onSubmit={() => submit(true)}
      footer={
        <>
          <AttachButton uploads={uploads} />
          <div className="flex-1" />
          <Button
            disabled={!text.trim() || uploads.busy}
            busy={create.isPending && !startNow.current}
            onClick={() => submit(false)}
          >
            Save for later
          </Button>
          <Button
            look="primary"
            type="submit"
            disabled={!text.trim() || !chosen || uploads.busy}
            busy={create.isPending && startNow.current}
          >
            Start task
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        <TextArea
          label="What should get done?"
          rows={5}
          autoFocus
          value={text}
          placeholder={chosen ? `For example: ${exampleFor(chosen.template)}` : ""}
          onChange={(event) => useNewTask.setState({ text: event.target.value })}
          error={error instanceof ApiError ? error.fields["description"] : undefined}
        />
        <AttachmentList uploads={uploads} />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label="Teammate"
            value={chosen?.id ?? ""}
            onChange={(event) => useNewTask.setState({ agentId: event.target.value })}
            hint={
              agents.length === 0
                ? "Add a teammate first. You can save the task until then."
                : undefined
            }
          >
            {agents.length === 0 && <option value="">Nobody yet</option>}
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
                {agent.role && `, ${agent.role.toLowerCase()}`}
                {agent.paused && " (paused)"}
              </option>
            ))}
          </SelectField>
          <SelectField
            label="Project"
            optional
            value={projectId}
            onChange={(event) => setProjectId(event.target.value)}
          >
            <option value="">None</option>
            {projects.data?.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </SelectField>
        </div>
        {error && <ErrorText>{error.message}</ErrorText>}
      </div>
    </Dialog>
  );
}

const EXAMPLES: Record<string, string> = {
  software_engineer: "fix the failing date test and explain the cause",
  research_assistant: "compare three open-source newsletter tools, with sources",
  email_assistant: "summarize my unread email and draft replies to anything urgent",
  project_manager: "plan the launch of our newsletter and hand out the work",
  customer_support: "draft a reply to a customer whose export keeps failing",
  marketing_assistant: "write three post ideas about our new release",
  personal_assistant: "find a free hour this week for a dentist appointment",
};

function exampleFor(template: string): string {
  return EXAMPLES[template] ?? "read the attached notes and list the open questions";
}
