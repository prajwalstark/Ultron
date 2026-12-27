import { FolderSimpleIcon, PlusIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { ProjectIn, ProjectOut } from "../api/types";
import { Button } from "../ui/button";
import { Confirm, Dialog } from "../ui/dialog";
import { ErrorText, SelectField, TextArea, TextField } from "../ui/field";
import { Empty, Loaded, Rows, Section } from "../ui/page";

export function Projects() {
  const projects = useGet("GET /projects");
  const [editing, setEditing] = useState<ProjectOut | "new" | null>(null);
  const add = (
    <Button small icon={PlusIcon} onClick={() => setEditing("new")}>
      Add project
    </Button>
  );
  return (
    <Section title="Projects" aside={projects.data?.length ? add : undefined}>
      <p className="mb-4 max-w-[65ch] text-muted">
        A project has shared notes and, if you like, a code repository. A teammate that works on one
        gets its own copy of the code and pushes a branch, never to the main branch.
      </p>
      <Loaded query={projects} rows={2}>
        {(all) =>
          all.length === 0 ? (
            <Empty icon={FolderSimpleIcon} title="No projects yet" action={add} />
          ) : (
            <Rows>
              {all.map((project) => (
                <Row key={project.id} project={project} onEdit={() => setEditing(project)} />
              ))}
            </Rows>
          )
        }
      </Loaded>
      {editing && (
        <ProjectForm
          {...(editing === "new" ? {} : { project: editing })}
          onClose={() => setEditing(null)}
        />
      )}
    </Section>
  );
}

function Row({ project, onEdit }: { project: ProjectOut; onEdit: () => void }) {
  const path = { project_id: project.id };
  const test = useAct("POST /projects/{project_id}/test", {
    done: (answer) => `The repository can be read. Its main branch is ${answer.default_branch}.`,
    refresh: ["GET /projects"],
  });
  const remove = useAct("DELETE /projects/{project_id}", {
    done: `${project.name} was deleted`,
    refresh: ["GET /projects", "GET /memory"],
  });
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3.5">
      <div className="min-w-0 flex-1 basis-60">
        <p className="font-semibold">{project.name}</p>
        {project.description && <p className="text-muted">{project.description}</p>}
        {project.repo_url && (
          <p className="text-sm text-muted [overflow-wrap:anywhere]">{project.repo_url}</p>
        )}
      </div>
      <div className="flex gap-2">
        {project.repo_url && (
          <Button small busy={test.isPending} onClick={() => test.mutate({ path })}>
            Test access
          </Button>
        )}
        <Button small onClick={onEdit}>
          Change
        </Button>
        <Confirm
          title={`Delete ${project.name}?`}
          text="Its notes are deleted. The code repository itself is not touched, and finished tasks stay."
          action="Delete project"
          onConfirm={() => remove.mutateAsync({ path })}
        >
          {(open) => (
            <Button small onClick={open}>
              Delete
            </Button>
          )}
        </Confirm>
      </div>
    </li>
  );
}

function ProjectForm({ project, onClose }: { project?: ProjectOut; onClose: () => void }) {
  const apps = useGet("GET /integrations");
  const accounts = (apps.data ?? [])
    .filter((a) => a.key === "github" || a.key === "gitlab")
    .flatMap((a) => a.connections.map((c) => ({ id: c.id, label: `${a.name}: ${c.account}` })));
  const [form, setForm] = useState<Required<ProjectIn>>({
    name: project?.name ?? "",
    description: project?.description ?? "",
    repo_url: project?.repo_url ?? "",
    default_branch: project?.default_branch ?? "",
    connection_id: project?.connection_id ?? null,
    test_command: project?.test_command ?? "",
  });
  const refresh = ["GET /projects", "GET /memory"] as const;
  const add = useAct("POST /projects", {
    quiet: true,
    done: "Project added",
    refresh: [...refresh],
    onSuccess: onClose,
  });
  const change = useAct("PUT /projects/{project_id}", {
    quiet: true,
    done: "Saved",
    refresh: [...refresh],
    onSuccess: onClose,
  });
  const active = project ? change : add;
  const errors = active.error instanceof ApiError ? active.error.fields : {};
  const bind = (name: Exclude<keyof ProjectIn, "connection_id">) => ({
    value: form[name],
    error: errors[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={project ? `Change ${project.name}` : "Add a project"}
      onSubmit={() =>
        project
          ? change.mutate({ path: { project_id: project.id }, body: form })
          : add.mutate({ body: form })
      }
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button look="primary" type="submit" busy={active.isPending} disabled={!form.name.trim()}>
            {project ? "Save changes" : "Add project"}
          </Button>
        </>
      }
    >
      <div className="grid gap-5">
        <TextField label="Name" maxLength={100} {...bind("name")} />
        <TextArea label="Description" optional rows={2} {...bind("description")} />
        <TextField
          label="Code repository"
          optional
          type="url"
          spellCheck={false}
          placeholder="https://github.com/owner/name"
          {...bind("repo_url")}
        />
        {form.repo_url && (
          <>
            <SelectField
              label="Account for private repositories"
              optional
              value={form.connection_id ?? ""}
              error={errors["connection_id"]}
              hint={
                accounts.length === 0
                  ? "Connect GitHub or GitLab under Integrations to use a private repository or to push."
                  : undefined
              }
              onChange={(event) => setForm({ ...form, connection_id: event.target.value || null })}
            >
              <option value="">None, the repository is public</option>
              {accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.label}
                </option>
              ))}
            </SelectField>
            <TextField
              label="Main branch"
              optional
              spellCheck={false}
              hint="Found automatically when empty."
              {...bind("default_branch")}
            />
            <TextField
              label="Command that runs the tests"
              optional
              spellCheck={false}
              placeholder="npm test"
              hint="Teammates run it in their isolated workspace before they report."
              {...bind("test_command")}
            />
          </>
        )}
        {active.error && <ErrorText>{active.error.message}</ErrorText>}
      </div>
    </Dialog>
  );
}
