import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// The first render of a page in a test file runs all its code for the first time. On a machine with
// 2 processors and other work, this takes 1.2 to 2.0 seconds. A second render takes 0.4 to 0.9 seconds.
// The usual limit of 1 second is thus too short. Vitest stops a test after 5 seconds.
configure({ asyncUtilTimeout: 3000 });

afterEach(() => {
  cleanup();
  localStorage.clear();
});

// jsdom has no modal dialog. The browser also traps the focus in a modal dialog.
if (!("showModal" in HTMLDialogElement.prototype)) {
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) {
      this.open = true;
    },
    close(this: HTMLDialogElement) {
      this.open = false;
    },
  });
}
