import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ConfirmDialog } from "./ConfirmDialog";

it("先に保存ボタンがあっても、開いた直後は編集を続けるボタンにフォーカスする", () => {
  const prototype = HTMLDialogElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(prototype, "showModal");
  Object.defineProperty(prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.open = true;
      this.querySelector("button")?.focus();
    },
  });
  try {
    render(
      <ConfirmDialog
        open
        title="未保存の変更があります"
        cancelLabel="編集を続ける"
        confirmLabel="破棄して移動"
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      >
        <button type="button">保存して移動</button>
      </ConfirmDialog>,
    );
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "編集を続ける" }));
  } finally {
    if (descriptor) Object.defineProperty(prototype, "showModal", descriptor);
    else Reflect.deleteProperty(prototype, "showModal");
  }
});
