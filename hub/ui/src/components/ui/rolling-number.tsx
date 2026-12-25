"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { AnimatePresence, animate, motion, useReducedMotion, useReducedMotionConfig } from "motion/react";

export type RollingNumberSize = "md" | "lg";
export type RollingNumberDirection = "up" | "down";

export interface RollingNumberProps {
  /** The number to show. When it changes, it counts from the last shown value to the new one, in place. */
  value: number;
  /** Turns the number into text, on every frame of the count; currency, separators and units stay put. Default: US dollars with cents. */
  format?: (value: number) => string;
  /** md: 20 px figures with a 20 px chip. lg: 36 px figures with a 24 px chip (default). */
  size?: RollingNumberSize;
  /**
   * The chip after the number. Leave it out and it shows the last change once the value moves
   * (+$1,284.60); pass a number to show that change instead; false hides it.
   */
  delta?: number | false;
  /** Formats the chip's amount, without its sign. Defaults to `format`. */
  formatDelta?: (amount: number) => string;
  /** Which way is good news: up (default) shows a rise in green and a fall in red; down swaps them. */
  goodDirection?: RollingNumberDirection;
  /** No longer used: the whole number counts at once, so there is nothing to stagger. Still accepted, so older code keeps working. */
  stagger?: number;
  /** Reads the final value out once each count lands, in a polite live region (default true). Turn it off for numbers that change every second. */
  announce?: boolean;
  /** Spoken before the value in the announcement, e.g. "Available balance". */
  label?: string;
  className?: string;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const formatUsd = (n: number) => usd.format(n);
const MINUS = "−";
const SIZES: Record<RollingNumberSize, { text: string; gap: string; chip: string }> = {
  lg: { text: "text-[36px] leading-[44px] tracking-[-0.022em]", gap: "gap-x-3 gap-y-1", chip: "h-6 px-2 text-[13px] leading-5 tracking-[-0.003em]" },
  md: { text: "text-[20px] leading-6 tracking-[-0.017em]", gap: "gap-x-2 gap-y-1", chip: "h-5 px-1.5 text-[12px] leading-4" },
};

const noSubscribe = () => () => {};
/**
 * Reduced motion: the visitor's setting, or a parent MotionConfig set to "always" (a frozen preview). Read only after
 * hydration so the server and the first client render match.
 */
function useReduce() {
  const prefers = useReducedMotion();
  const forced = useReducedMotionConfig();
  const hydrated = useSyncExternalStore(noSubscribe, () => true, () => false);
  return hydrated && Boolean(prefers || forced);
}

/** Decimal places in the value as written (at most 6), so the frames of a count never show more digits than the value has. */
const places = (n: number) => Math.min(6, (String(n).split(".")[1] ?? "").length);

/**
 * A number that counts from the last shown value to the new one in place, with a chip for the change: up in green,
 * down in red.
 */
export function RollingNumber({
  value,
  format = formatUsd,
  size = "lg",
  delta,
  formatDelta,
  goodDirection = "up",
  announce = true,
  label,
  className = "",
}: RollingNumberProps) {
  const reduce = useReduce();
  const text = format(value);
  const s = SIZES[size];

  // The last value and its change, adjusted while rendering (no effect, no extra paint).
  const [last, setLast] = useState({ value, text, change: 0 });
  if (value !== last.value || text !== last.text) {
    setLast({ value, text, change: value - last.value });
  }

  // The count: about 0.6 s on an ease-out, from wherever the last count is (even mid-way) to the new value.
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const step = 10 ** places(value);
    const controls = animate(from.current, value, {
      duration: reduce ? 0 : 0.6,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (v) => {
        from.current = v;
        setShown(v === value ? v : Math.round(v * step) / step);
      },
    });
    return () => controls.stop();
  }, [value, reduce]);

  const shownDelta = delta === false ? null : typeof delta === "number" ? delta : last.change !== 0 ? last.change : null;
  const fmtDelta = formatDelta ?? format;
  const deltaText = shownDelta === null ? "" : `${shownDelta > 0 ? "+" : shownDelta < 0 ? MINUS : ""}${fmtDelta(Math.abs(shownDelta))}`;
  const good = shownDelta === null || shownDelta === 0 ? null : (shownDelta > 0) === (goodDirection === "up");
  const tone = good === null ? "bg-muted text-fg-muted" : good ? "bg-success-soft text-success-text" : "bg-danger-soft text-danger-text";

  // One announcement per change, once the count has landed.
  const [spoken, setSpoken] = useState("");
  // The last text handled: skips the first render (and its Strict Mode replay), never a later return to it.
  const seenText = useRef(text);
  useEffect(() => {
    // Tracked while muted too, so turning announce on speaks only the next change.
    const changed = text !== seenText.current;
    seenText.current = text;
    if (!announce || !changed) return;
    setSpoken("");
    const words = shownDelta ? `, ${shownDelta > 0 ? "up" : "down"} ${fmtDelta(Math.abs(shownDelta))}` : "";
    const id = window.setTimeout(() => setSpoken(`${label ? `${label}: ` : ""}${text}${words}`), reduce ? 0 : 650);
    return () => window.clearTimeout(id);
    // Speak once per new text; the wording follows that text.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, announce]);

  return (
    // The chip moves under the number when the line is too narrow for both.
    <span className={`relative inline-flex min-w-0 flex-wrap items-center ${s.gap} ${className}`}>
      <span className={`relative whitespace-nowrap font-medium text-fg tabular-nums ${s.text}`}>
        <span className="sr-only">{text}</span>
        {/* The counting figures are generated content, so the hidden copy adds nothing to copied text or textContent. */}
        <span aria-hidden data-n={format(shown)} className="select-none whitespace-pre before:content-[attr(data-n)]" />
      </span>
      <AnimatePresence initial={false} mode="popLayout">
        {deltaText && (
          <motion.span
            key={`${deltaText}${last.value}`}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, transition: { duration: 0.12 } }}
            transition={reduce ? { duration: 0.15 } : { duration: 0.28, delay: 0.08 }}
            className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-full font-medium tabular-nums ${s.chip} ${tone}`}
          >
            {deltaText}
          </motion.span>
        )}
      </AnimatePresence>
      <span role="status" aria-live="polite" className="sr-only">
        {spoken}
      </span>
    </span>
  );
}
