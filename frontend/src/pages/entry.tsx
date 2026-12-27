import { type FormEvent, useState } from "react";
import { ApiError } from "../api/client";
import { queryClient, useAct } from "../api/queries";
import type { AuthState, Avatar } from "../api/types";
import { useTitle } from "../lib/hooks";
import { Button } from "../ui/button";
import { ErrorText, TextField } from "../ui/field";
import { COLORS, Flag, PATTERN_NAMES } from "../ui/flag";

const HOIST: Avatar[] = PATTERN_NAMES.map((symbol, i) => ({
  symbol,
  color: COLORS[(i * 3) % 8] ?? "indigo",
}));

/** The first screen: create the first account, or sign in. */
export function Entry({ state }: { state: AuthState }) {
  useTitle(state.setup_required ? "Set up" : "Sign in");
  return (
    <main className="grid min-h-dvh md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <div className="flex flex-col justify-between gap-8 bg-surface px-6 py-8 md:order-2 md:px-14 md:py-12">
        <div className="m-auto grid w-full max-w-md gap-7">
          <div className="flex items-center gap-2.5 text-lg font-bold">
            <img src="/icon.svg" alt="" width={28} height={28} />
            OpenTeammate
          </div>
          {state.setup_required ? <Setup codeRequired={state.setup_code_required} /> : <SignIn />}
        </div>
        <p className="mx-auto w-full max-w-md text-sm text-muted">Version {state.version}</p>
      </div>
      <Hoist />
    </main>
  );
}

function Hoist() {
  return (
    <div
      aria-hidden="true"
      className="hidden content-center justify-items-center gap-3 overflow-hidden bg-(--flag-indigo) md:grid"
    >
      {HOIST.slice(0, 6).map((avatar, i) => (
        <div
          key={avatar.symbol}
          className="animate-hoist"
          style={{ animationDelay: `${i * 70}ms` }}
        >
          <Flag avatar={avatar} size={104} className="shadow-float" />
        </div>
      ))}
    </div>
  );
}

function entered(state: unknown): void {
  // The answer sets the cookie; loading the state again opens the app.
  void state;
  void queryClient.invalidateQueries({ queryKey: ["GET /auth/state"] });
}

function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useAct("POST /auth/login", { quiet: true, onSuccess: entered });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    login.mutate({ body: { email, password } });
  };
  return (
    <form onSubmit={submit} className="grid gap-5" noValidate>
      <h1 className="text-3xl">Sign in</h1>
      <TextField
        label="Email address"
        type="email"
        autoComplete="username"
        autoFocus
        required
        value={email}
        onChange={(event) => setEmail(event.target.value)}
      />
      <TextField
        label="Password"
        type="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
      />
      {login.error && <ErrorText>{login.error.message}</ErrorText>}
      <Button look="primary" type="submit" busy={login.isPending} disabled={!email || !password}>
        Sign in
      </Button>
      <p className="text-sm text-muted">
        Forgot your password? An administrator can set a new one, or run{" "}
        <code className="font-mono">openteammate reset-password</code> on the server.
      </p>
    </form>
  );
}

function Setup({ codeRequired }: { codeRequired: boolean }) {
  const [form, setForm] = useState({ name: "", email: "", password: "", setup_code: "" });
  const setup = useAct("POST /auth/setup", { quiet: true, onSuccess: entered });
  const fields = setup.error instanceof ApiError ? setup.error.fields : {};
  const bind = (name: keyof typeof form) => ({
    value: form[name],
    error: fields[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setup.mutate({
      body: { ...form, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC" },
    });
  };
  return (
    <form onSubmit={submit} className="grid gap-5" noValidate>
      <div>
        <h1 className="text-3xl">Set up your workspace</h1>
        <p className="mt-2 text-muted">
          This account runs everything. It is stored on this server only; nothing is sent anywhere
          else.
        </p>
      </div>
      <TextField label="Your name" autoComplete="name" autoFocus {...bind("name")} />
      <TextField label="Email address" type="email" autoComplete="username" {...bind("email")} />
      <TextField
        label="Password"
        type="password"
        autoComplete="new-password"
        hint="At least 10 characters."
        {...bind("password")}
      />
      {codeRequired && (
        <TextField
          label="Setup code"
          autoComplete="off"
          hint="It is in the server's log. It proves that you run this server."
          {...bind("setup_code")}
        />
      )}
      {setup.error && Object.keys(fields).length === 0 && (
        <ErrorText>{setup.error.message}</ErrorText>
      )}
      <Button
        look="primary"
        type="submit"
        busy={setup.isPending}
        disabled={
          !form.name ||
          !form.email ||
          form.password.length < 10 ||
          (codeRequired && !form.setup_code)
        }
      >
        Create account
      </Button>
    </form>
  );
}
