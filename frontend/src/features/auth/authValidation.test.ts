import { afterEach, describe, expect, it } from "vitest";

import {
  emailRequestBlockedReason,
  loginBlockedReason,
  looksLikeEmail,
  validateEmail,
  validateMfaCode,
  validateNewPassword,
  validatePasswordConfirmation,
  validateUsername,
} from "./authValidation";
import {
  readLastEmail,
  readLastLoginIdentifier,
  rememberEmail,
  rememberLoginIdentifier,
} from "./rememberedIdentity";

afterEach(() => {
  window.localStorage.clear();
});

describe("authValidation", () => {
  it("メールアドレスの必須・形式を検証する", () => {
    expect(validateEmail("")).toBe("メールアドレスを入力してください。");
    expect(validateEmail("not-an-email")).toContain("形式が正しくありません");
    expect(validateEmail(" user@example.com ")).toBeNull();
    expect(looksLikeEmail("user@example.com")).toBe(true);
    expect(looksLikeEmail("admin")).toBe(false);
  });

  it("ユーザー名の文字数と使える文字を検証する", () => {
    expect(validateUsername("ab")).toContain("3 文字以上");
    expect(validateUsername("user name")).toContain("半角英数字");
    expect(validateUsername("user.name_1")).toBeNull();
  });

  it("パスワードは 12 文字以上で確認用と一致するかを見る", () => {
    expect(validateNewPassword("short")).toContain("12 文字以上");
    expect(validateNewPassword("123456789012")).toBeNull();
    expect(validatePasswordConfirmation("123456789012", "")).toBe(
      "確認用のパスワードを入力してください。",
    );
    expect(validatePasswordConfirmation("123456789012", "123456789013")).toBe(
      "確認用のパスワードが一致しません。",
    );
    expect(validatePasswordConfirmation("123456789012", "123456789012")).toBeNull();
  });

  it("送信できない理由を返す（空欄・reCAPTCHA）", () => {
    expect(
      loginBlockedReason({
        username: " ",
        password: "",
        recaptchaRequired: false,
        captchaToken: "",
      }),
    ).toContain("ユーザー名またはメールアドレス");
    expect(
      loginBlockedReason({
        username: "admin",
        password: "",
        recaptchaRequired: false,
        captchaToken: "",
      }),
    ).toContain("パスワード");
    expect(
      loginBlockedReason({
        username: "admin",
        password: "secret",
        recaptchaRequired: true,
        captchaToken: "",
      }),
    ).toContain("reCAPTCHA");
    expect(
      loginBlockedReason({
        username: "admin",
        password: "secret",
        recaptchaRequired: false,
        captchaToken: "",
      }),
    ).toBeNull();

    expect(
      emailRequestBlockedReason({
        email: "bad",
        recaptchaRequired: false,
        captchaToken: "",
        actionLabel: "確認メールを送信",
      }),
    ).toContain("形式が正しくありません");
    expect(
      emailRequestBlockedReason({
        email: "",
        recaptchaRequired: false,
        captchaToken: "",
        actionLabel: "確認メールを送信",
      }),
    ).toContain("確認メールを送信できます");
    expect(validateMfaCode(" ")).toBe("認証コードを入力してください。");
  });
});

describe("rememberedIdentity", () => {
  it("ユーザー名とメールアドレスを保持し、空にすると消す", () => {
    rememberLoginIdentifier(" admin ");
    rememberEmail("user@example.com");
    expect(readLastLoginIdentifier()).toBe("admin");
    expect(readLastEmail()).toBe("user@example.com");

    rememberLoginIdentifier("");
    rememberEmail("   ");
    expect(readLastLoginIdentifier()).toBe("");
    expect(readLastEmail()).toBe("");
  });
});
