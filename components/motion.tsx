"use client";

// Copied from the private @infosiva/shared-ui 1.4.4 so this repo installs and builds without access to it.
import { motion, MotionConfig, useReducedMotion, useSpring } from "framer-motion";
import { useRef, type ComponentProps, type MouseEvent, type ReactNode } from "react";

// Wrap the app once. Honours the system reduced-motion setting everywhere.
export function MotionProvider({ children }: { children: ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}

// pulls toward cursor, springs back. Plain press on touch/reduced motion.
export function MagneticButton({
  children,
  className = "",
  strength = 0.25,
  style,
  ...rest
}: {
  children: ReactNode;
  className?: string;
  strength?: number;
} & Omit<ComponentProps<typeof motion.button>, "children" | "className">) {
  const reduce = useReducedMotion();
  const ref = useRef<HTMLButtonElement>(null);
  const x = useSpring(0, { stiffness: 220, damping: 18 });
  const y = useSpring(0, { stiffness: 220, damping: 18 });
  const onMove = (e: MouseEvent<HTMLButtonElement>) => {
    if (reduce || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    x.set((e.clientX - (r.left + r.width / 2)) * strength);
    y.set((e.clientY - (r.top + r.height / 2)) * strength);
  };
  const reset = () => {
    x.set(0);
    y.set(0);
  };
  return (
    <motion.button
      ref={ref}
      onMouseMove={onMove}
      onMouseLeave={reset}
      whileTap={{ scale: 0.96 }}
      style={{
        background: "var(--accent, #6366f1)",
        color: "var(--on-accent, #fff)",
        ...style,
        x,
        y,
      }}
      className={`inline-flex items-center justify-center gap-2 rounded-xl px-5 py-3 font-semibold ${className}`}
      {...rest}
    >
      {children}
    </motion.button>
  );
}
