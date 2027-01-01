// Testing Library の DOM マッチャ（toBeDisabled など）を vitest の expect に足す。
import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
