import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// Pages are loaded lazily; the default of 1 s is too short when several test workers share the CPU.
configure({ asyncUtilTimeout: 4000 });

// Node 24's undici Request rejects jsdom's cross-realm AbortSignal during React Router navigations.
const NativeRequest = globalThis.Request;
if (typeof NativeRequest === "function") {
  const isNativeSignal = (signal: AbortSignal): boolean => {
    try {
      new NativeRequest("http://localhost", { signal });
      return true;
    } catch {
      return false;
    }
  };
  globalThis.Request = class PatchedRequest extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      if (init?.signal && !isNativeSignal(init.signal)) {
        const rest = { ...init };
        delete rest.signal;
        super(input, rest);
      } else {
        super(input, init);
      }
    }
  };
}

afterEach(() => cleanup());
