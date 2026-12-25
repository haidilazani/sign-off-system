// Everything before the vault is open: the owner account, signing in, and the two ways to be on the wrong page.
import { LockKeyhole } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { AlertBanner } from "./components/ui/alert-banner";
import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import { PasswordInput, type PasswordRule } from "./components/ui/password-input";
import { ApiError, enter, useHub } from "./hub";

export const passwordRules = (minimum: number): PasswordRule[] => [
  { label: `At least ${minimum} characters`, test: (v) => [...v].length >= minimum },
  { label: "One number or symbol", test: (v) => /[\d\W_]/.test(v) },
];

// Browsers offer to save passwords, which may sync them to an online account
export const quiet = { autoComplete: "off", spellCheck: false, autoCapitalize: "off", autoCorrect: "off" } as const;

function Frame({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return (
    <main className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-[400px] rounded-[20px] bg-surface p-6 shadow-[var(--shadow-card)] sm:p-8">
        <span className="mb-5 grid size-11 place-items-center rounded-2xl bg-inverse text-[var(--inverse-fg)]">
          <LockKeyhole aria-hidden className="size-5" strokeWidth={1.5} />
        </span>
        <h1 className="text-xl font-semibold tracking-tight text-fg">{title}</h1>
        <p role="status" className="mt-1.5 text-sm text-fg-muted">{text}</p>
        {children}
      </div>
    </main>
  );
}

function Account({ creating }: { creating: boolean }) {
  const { note, minPassword } = useHub();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [wrong, setWrong] = useState<{ field: "username" | "password" | "again"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [until, setUntil] = useState(0);
  const [left, setLeft] = useState(0);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (!until) return;
    const tick = () => {
      const seconds = Math.ceil((until - Date.now()) / 1000);
      setLeft(Math.max(0, seconds));
      if (seconds <= 0) {
        setUntil(0);
        setWrong(null);
      }
    };
    tick();
    const timer = setInterval(tick, 250);
    return () => clearInterval(timer);
  }, [until]);

  const refuse = (field: "username" | "password" | "again", text: string) => {
    setWrong({ field, text });
    form.current?.querySelector<HTMLInputElement>(`[name=${field}]`)?.focus();
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || left) return;
    setWrong(null);
    if (!username.trim()) return refuse("username", "Enter your username.");
    if (!password) return refuse("password", "Enter your password.");
    if (creating && [...password].length < minPassword) return refuse("password", `Use at least ${minPassword} characters.`);
    if (creating && password !== again) return refuse("again", "The two passwords are different. Type this one again.");
    setBusy(true);
    try {
      await enter(creating ? "create" : "unlock", username, password);
    } catch (error) {
      setBusy(false);
      const { message, wait } = error as ApiError;
      if (wait) setUntil(Date.now() + wait * 1000);
      refuse("password", message);
    }
  }

  const error = (field: string) => (wrong?.field === field ? wrong.text : undefined);
  return (
    <Frame title={creating ? "Create the owner account" : "Sign in to your hub"}
      text={creating ? "This is the only account. It has full access, and nobody else can sign in." : "Your documents are stored encrypted on this computer."}>
      {note && <AlertBanner className="mt-5" title={note} />}
      <form ref={form} onSubmit={submit} noValidate className="mt-6 flex flex-col gap-4">
        <Input {...quiet} name="username" label="Username" maxLength={64} autoFocus value={username} onValueChange={setUsername} error={error("username")} />
        <PasswordInput {...quiet} name="password" label="Password" placeholder="" value={password} onValueChange={setPassword}
          meter={creating} rules={passwordRules(minPassword)} error={error("password")} />
        {creating && <PasswordInput {...quiet} name="again" label="Password again" placeholder="" meter={false} value={again} onValueChange={setAgain} error={error("again")} />}
        {creating && (
          <AlertBanner variant="warning" title="There is no reset">
            If you forget the username or password, everything in the vault is lost for good.
          </AlertBanner>
        )}
        <Button type="submit" size="lg" loading={busy} disabled={left > 0} className="w-full">
          {left ? `Wait ${left} s` : creating ? "Create account" : "Sign in"}
        </Button>
      </form>
      <p className="mt-4 text-[13px] leading-5 text-fg-subtle">If your browser offers to save the password, it may also sync it to an online account.</p>
    </Frame>
  );
}

export function Gate() {
  const { gate } = useHub();
  if (gate === "nokey") {
    return <Frame title="Open the address from the terminal" text="This page was opened without the hub's current key. Copy the whole address the hub printed in its terminal, including the part after #, and open it here. The key changes each time the hub starts." />;
  }
  if (gate === "offline") return <Frame title="The hub is not answering" text="Check that it is still running on this computer. This page reconnects by itself." />;
  if (gate === "connecting") return null;
  return <Account key={gate} creating={gate === "create"} />;
}
