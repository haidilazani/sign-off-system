import { useState, type FormEvent } from "react";
import { AlertBanner } from "../components/ui/alert-banner";
import { Avatar } from "../components/ui/avatar";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { PasswordInput } from "../components/ui/password-input";
import { ThemeToggle } from "../components/ui/theme-toggle";
import { passwordRules, quiet } from "../Gate";
import { changePassword, lock, plural, useHub, type Overview } from "../hub";
import { Card, CardTitle, Facts, Page } from "../parts";
import { setTheme, useTheme } from "../theme";

function ChangePassword() {
  const { minPassword } = useHub();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [wrong, setWrong] = useState<{ field: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const error = (field: string) => (wrong?.field === field ? wrong.text : undefined);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setDone(false);
    setWrong(null);
    if (!current) return setWrong({ field: "current", text: "Enter your current password." });
    if ([...next].length < minPassword) return setWrong({ field: "next", text: `Use at least ${minPassword} characters.` });
    if (next !== again) return setWrong({ field: "again", text: "The two new passwords are different." });
    setBusy(true);
    const { problem } = await changePassword(current, next);
    setBusy(false);
    if (problem) return setWrong({ field: "current", text: problem });
    setCurrent("");
    setNext("");
    setAgain("");
    setDone(true);
  }

  return (
    <Card>
      <CardTitle>Change password</CardTitle>
      <form noValidate onSubmit={submit} className="flex max-w-[420px] flex-col gap-4">
        <PasswordInput {...quiet} label="Current password" placeholder="" meter={false} value={current} onValueChange={setCurrent} error={error("current")} />
        <PasswordInput {...quiet} label="New password" placeholder="" value={next} onValueChange={setNext} rules={passwordRules(minPassword)} error={error("next")} />
        <PasswordInput {...quiet} label="New password again" placeholder="" meter={false} value={again} onValueChange={setAgain} error={error("again")} />
        {done && <AlertBanner variant="success" title="Password changed">Use the new one the next time you sign in. Older backups of the vault still open with the old one.</AlertBanner>}
        <Button type="submit" size="lg" loading={busy} className="self-start">Change password</Button>
      </form>
    </Card>
  );
}

export function Account({ data }: { data: Overview }) {
  const theme = useTheme();
  const { account, idle_lock_minutes } = data.hub;
  return (
    <Page title="Account" text="This is the only account. Nobody else can sign in to this hub.">
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Card className="flex flex-col gap-5">
          <div className="flex items-center gap-3">
            <Avatar name={account} size="lg" />
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-lg font-semibold text-fg"><bdi>{account}</bdi></h2>
              <Badge tone="accent">Owner, full access</Badge>
            </div>
          </div>
          <Facts rows={[
            ["Theme", <ThemeToggle key="theme" content="labels" value={theme} onValueChange={setTheme} />],
            ["Auto-lock", `After ${plural(idle_lock_minutes, "idle minute")}`],
          ]} />
          <Button variant="secondary" size="lg" className="self-start" onClick={lock}>Lock the hub now</Button>
          <p className="text-[13px] text-fg-subtle">Locking stops every subsystem and drops the keys from memory. Waiting jobs run after you sign in again.</p>
        </Card>
        <ChangePassword />
      </div>
    </Page>
  );
}
