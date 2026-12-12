import { describe, expect, it, vi } from "vitest";
import { ApiError, createSaasClient, messageOf } from "@/saas/api";
import { usedPercent } from "@/saas/AccountScreen";
import { quotaFrom } from "@/saas/QuotaBanner";
import type { UsageLine } from "@/saas/api";

/** Build a fake fetch returning one JSON response. */
function fakeFetch(status: number, body: unknown, calls: Array<[string, RequestInit]> = []) {
  return vi.fn(async (url: string, init: RequestInit) => {
    calls.push([url, init]);
    return new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }) as unknown as typeof fetch;
}

describe("createSaasClient", () => {
  it("sends the bearer token and parses the plan catalogue", async () => {
    const calls: Array<[string, RequestInit]> = [];
    const client = createSaasClient({
      baseUrl: "https://api.test",
      getToken: () => "tok_123",
      fetchImpl: fakeFetch(200, [{ plan_id: "pro" }], calls),
    });

    const plans = await client.planCatalogue();

    expect(plans).toHaveLength(1);
    expect(calls[0]?.[0]).toBe("https://api.test/v1/plans");
    const headers = calls[0]?.[1].headers as Record<string, string>;
    expect(headers["Authorization"]).toBe("Bearer tok_123");
  });

  it("omits the auth header when there is no token", async () => {
    const calls: Array<[string, RequestInit]> = [];
    const client = createSaasClient({
      baseUrl: "https://api.test",
      fetchImpl: fakeFetch(200, { tenant_id: "t1" }, calls),
    });

    await client.signup("a@b.co", "correct horse battery", "Acme");
    const headers = calls[0]?.[1].headers as Record<string, string>;
    expect(headers["Authorization"]).toBeUndefined();
    expect(JSON.parse(String(calls[0]?.[1].body))).toEqual({
      email: "a@b.co",
      password: "correct horse battery",
      organization_name: "Acme",
    });
  });

  it("turns an RFC 7807 body into an ApiError carrying every field", async () => {
    const client = createSaasClient({
      baseUrl: "https://api.test",
      fetchImpl: fakeFetch(429, {
        type: "https://errors.rag-refinement.dev/quota-exceeded",
        title: "Quota exceeded",
        status: 429,
        detail: "answer limit reached",
        plan_id: "free",
        limit: 50,
        used: 50,
      }),
    });

    const error = await client.usage().catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).problem.limit).toBe(50);
    expect(messageOf(error)).toBe("answer limit reached");
  });

  it("handles a 204 with no body", async () => {
    const client = createSaasClient({
      baseUrl: "https://api.test",
      fetchImpl: fakeFetch(204, null),
    });
    await expect(client.revokeKey("key_1")).resolves.toBeUndefined();
  });

  it("falls back to a generic problem when the body is not JSON", async () => {
    const fetchImpl = vi.fn(
      async () => new Response("<html>bad gateway</html>", { status: 502 }),
    ) as unknown as typeof fetch;
    const client = createSaasClient({ baseUrl: "https://api.test", fetchImpl });

    const error = await client.me().catch((caught: unknown) => caught);

    expect(messageOf(error)).toBe("HTTP 502");
  });
});

describe("usedPercent", () => {
  it("caps at 100 and treats unlimited as 0", () => {
    const over: UsageLine = { metric: "routing", used: 120, limit: 100, overage: 20 };
    const unlimited: UsageLine = { metric: "answers", used: 5, limit: null, overage: 0 };
    expect(usedPercent(over)).toBe(100);
    expect(usedPercent(unlimited)).toBe(0);
    expect(usedPercent({ metric: "x", used: 1, limit: 4, overage: 0 })).toBe(25);
  });
});

describe("quotaFrom", () => {
  it("recognises only the metering 429", () => {
    const quota = new ApiError({
      type: "https://errors.rag-refinement.dev/quota-exceeded",
      title: "Quota exceeded",
      status: 429,
      limit: 50,
    });
    expect(quotaFrom(quota)?.limit).toBe(50);

    const rateLimited = new ApiError({
      type: "https://errors.rag-refinement.dev/rate-limited",
      title: "Too many requests",
      status: 429,
    });
    expect(quotaFrom(rateLimited)).toBeNull();
    expect(quotaFrom(new Error("boom"))).toBeNull();
  });
});
