import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SignInScreen } from "@/screens/SignInScreen";
import type { CredentialKind } from "@/config";

function makeClient(verify: (kind: CredentialKind, value: string) => Promise<void>) {
  return { verifyCredential: vi.fn(verify) } as unknown as Parameters<
    typeof SignInScreen
  >[0]["client"];
}

describe("SignInScreen", () => {
  it("renders the credential-type tabs and the input", () => {
    render(
      <SignInScreen client={makeClient(vi.fn())} onSignedIn={vi.fn()} />,
    );
    expect(screen.getByRole("tab", { name: "Personal" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Enterprise" })).toBeTruthy();
    expect(screen.getByLabelText(/bearer token/i)).toBeTruthy();
  });

  it("switching to the Enterprise tab asks for an API key", () => {
    render(
      <SignInScreen client={makeClient(vi.fn())} onSignedIn={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Enterprise" }));
    expect(screen.getByLabelText(/api key/i)).toBeTruthy();
  });

  it("shows a validation error for an empty credential without probing", async () => {
    const verify = vi.fn();
    render(
      <SignInScreen client={makeClient(async () => undefined)} onSignedIn={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /verify & sign in/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/paste the bearer token/i);
    });
    expect(verify).not.toHaveBeenCalled();
  });

  it("verifies the credential and calls onSignedIn on success", async () => {
    const onSignedIn = vi.fn();
    const verify = vi.fn(async () => undefined);
    render(<SignInScreen client={makeClient(verify)} onSignedIn={onSignedIn} />);
    const input = screen.getByLabelText(/bearer token/i);
    fireEvent.change(input, { target: { value: "eyJhbGciOi.test.sig" } });
    fireEvent.click(screen.getByRole("button", { name: /verify & sign in/i }));
    await waitFor(() => {
      expect(onSignedIn).toHaveBeenCalledWith("jwt", "eyJhbGciOi.test.sig");
    });
    expect(verify).toHaveBeenCalledWith("jwt", "eyJhbGciOi.test.sig");
  });

  it("surfaces a rejection message when the API refuses the credential", async () => {
    render(
      <SignInScreen
        client={makeClient(async () => {
          throw new Error("rejected");
        })}
        onSignedIn={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByLabelText(/bearer token/i), {
      target: { value: "bad-token" },
    });
    fireEvent.click(screen.getByRole("button", { name: /verify & sign in/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/was rejected/i);
    });
  });
});
