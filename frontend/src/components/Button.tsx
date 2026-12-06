import type { ButtonHTMLAttributes, ReactNode } from "react";

/** Visual variant of the {@link Button} (component_library.md Button). */
export type ButtonVariant = "primary" | "secondary" | "ghost" | "destructive";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  children: ReactNode;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    "bg-gradient-brand text-text-on-primary shadow-elevation-1 hover:shadow-elevation-2 hover:brightness-110",
  secondary: "bg-surface text-text-primary hover:bg-surface-alt border border-border-subtle shadow-elevation-1",
  ghost: "bg-transparent text-primary hover:bg-accent-soft",
  destructive: "bg-error text-text-on-primary hover:opacity-90",
};

/**
 * Native button styled per the Phase 3 design tokens with a 44px minimum tap
 * target (GIGW v3.0) and visible keyboard focus from the global token style.
 *
 * @param variant - Visual treatment; defaults to `primary`.
 */
export function Button({
  variant = "primary",
  children,
  className,
  type,
  ...rest
}: ButtonProps): JSX.Element {
  return (
    <button
      type={type ?? "button"}
      className={[
        "inline-flex items-center justify-center gap-sm",
        "min-h-[44px] px-lg py-sm rounded-md",
        "text-body font-semibold",
        "transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
        VARIANT_CLASSES[variant],
        className ?? "",
      ].join(" ")}
      {...rest}
    >
      {children}
    </button>
  );
}
