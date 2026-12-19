import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { stubFetch } from "../test-utils";
import { checkMeta } from "./schemas";
import { useResource } from "./useResource";

describe("useResource", () => {
  it("loads, reports errors and retries", async () => {
    const fetchMock = stubFetch({ "data/meta.json": { status: 503 } });
    const { result } = renderHook(() => useResource("data/meta.json", checkMeta));
    expect(result.current[0].status).toBe("loading");
    await waitFor(() => {
      expect(result.current[0].status).toBe("error");
    });
    stubFetch();
    act(() => {
      result.current[1]();
    });
    expect(result.current[0].status).toBe("loading");
    await waitFor(() => {
      expect(result.current[0].status).toBe("ready");
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("reads as loading again when the URL changes", async () => {
    stubFetch({ "data/other.json": "pending" });
    const { result, rerender } = renderHook(({ url }) => useResource(url, checkMeta), { initialProps: { url: "data/meta.json" } });
    await waitFor(() => {
      expect(result.current[0].status).toBe("ready");
    });
    rerender({ url: "data/other.json" });
    expect(result.current[0].status).toBe("loading");
  });
});
