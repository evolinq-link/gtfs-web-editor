import QRCode from "qrcode";
import { useEffect, useState } from "react";

import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { validateMfaCode, validateRequired } from "./authValidation";
import {
  useConfirmMfaSetup,
  useCurrentUser,
  useDisableMfa,
  useRevokeAllTrustedDevices,
  useSetupMfa,
} from "./useAuth";

/**
 * MFA(TOTP)設定画面。
 *
 * 全員がオプションで有効化できる（必須化はしない）。設定の流れ:
 *   1. 「設定する」→ QRコードを表示（`otpauth://` URI をクライアント側で描画。
 *      サーバはQR画像を作らない）
 *   2. 認証アプリのコードを入力して確認 → 有効化 + 復旧コードを1回だけ表示
 *   3. 無効化は現在のパスワードでの再確認を要求する（`PasswordPage` と同じ理由）
 */
export function MfaSettingsPage() {
  const user = useCurrentUser();
  const setup = useSetupMfa();
  const confirmSetup = useConfirmMfaSetup();
  const disable = useDisableMfa();
  const revokeTrustedDevices = useRevokeAllTrustedDevices();
  const toast = useToast();

  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [savedAck, setSavedAck] = useState(false);
  const [disableOpen, setDisableOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");

  useEffect(() => {
    if (!setup.data) {
      setQrDataUrl(null);
      return;
    }
    let cancelled = false;
    void QRCode.toDataURL(setup.data.provisioning_uri).then((dataUrl) => {
      if (!cancelled) setQrDataUrl(dataUrl);
    });
    return () => {
      cancelled = true;
    };
  }, [setup.data]);

  const handleConfirm = (event: React.FormEvent) => {
    event.preventDefault();
    confirmSetup.mutate(
      { code },
      {
        onSuccess: (result) => {
          setRecoveryCodes(result.recovery_codes);
          setCode("");
        },
        onError: (error) => toast.showError(error),
      },
    );
  };

  const handleDone = () => {
    setRecoveryCodes(null);
    setSavedAck(false);
    setup.reset();
    toast.showSuccess("MFAを有効化しました");
  };

  const handleDisable = () => {
    disable.mutate(
      { current_password: currentPassword },
      {
        onSuccess: () => {
          toast.showSuccess("MFAを無効化しました");
          setDisableOpen(false);
          setCurrentPassword("");
          setup.reset();
        },
        onError: (error) => toast.showError(error),
      },
    );
  };

  const handleRevokeTrustedDevices = () => {
    revokeTrustedDevices.mutate(undefined, {
      onSuccess: (result) => {
        toast.showSuccess(
          "信頼済み端末をすべて解除しました",
          result.revoked > 0 ? `${result.revoked} 件（この端末を含む）` : "",
        );
      },
      onError: (error) => toast.showError(error),
    });
  };

  // --- 3. 復旧コードの表示(この画面でしか平文が見えない) -----------------------
  if (recoveryCodes !== null) {
    return (
      <div className="max-w-md">
        <h1 className="text-base font-semibold">復旧コードを保存してください</h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          認証アプリが使えなくなった場合、この復旧コードでログインできます。
          <strong>この画面を閉じると二度と表示されません。</strong>
        </p>

        <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <ul className="grid grid-cols-2 gap-2 font-mono text-sm">
            {recoveryCodes.map((item) => (
              <li
                key={item}
                className="rounded bg-slate-100 px-2 py-1 text-center dark:bg-slate-800"
              >
                {item}
              </li>
            ))}
          </ul>

          <label className="mt-4 flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={savedAck}
              onChange={(event) => setSavedAck(event.target.checked)}
            />
            復旧コードを安全な場所に保存しました
          </label>

          <button
            type="button"
            onClick={handleDone}
            disabled={!savedAck}
            className="mt-4 w-full rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            完了
          </button>
        </div>
      </div>
    );
  }

  // --- 2. 確認コードの入力(設定を開始した直後) --------------------------------
  if (setup.data) {
    const display = confirmSetup.error ? describeError(confirmSetup.error) : null;
    const fieldMessages = fieldErrorMap(confirmSetup.error);

    return (
      <div className="max-w-md">
        <h1 className="text-base font-semibold">MFAを設定</h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          認証アプリ（Google Authenticator 等）でQRコードを読み取り、表示された6桁のコードを入力してください。
        </p>

        <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          {qrDataUrl && (
            <img
              src={qrDataUrl}
              alt="MFA設定用QRコード"
              className="mx-auto h-48 w-48 rounded border border-slate-200 dark:border-slate-700"
            />
          )}

          <form onSubmit={handleConfirm} className="mt-4" noValidate>
            <label htmlFor="mfa-code" className="block text-sm font-medium">
              確認コード
            </label>
            <input
              id="mfa-code"
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              required
              autoFocus
              value={code}
              onChange={(event) => setCode(event.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
            />
            {fieldMessages.code && (
              <p className="mt-1 text-xs text-red-700 dark:text-red-400">{fieldMessages.code}</p>
            )}

            {display && (
              <div
                role="alert"
                className="mt-3 rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100"
              >
                <p className="font-medium">{display.title}</p>
                <p className="mt-0.5">{display.message}</p>
              </div>
            )}

            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setup.reset()}
                className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
              >
                キャンセル
              </button>
              <button
                type="submit"
                disabled={confirmSetup.isPending || code.trim() === ""}
                className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {confirmSetup.isPending ? "確認中…" : "有効化する"}
              </button>
            </div>
            {validateMfaCode(code) && !confirmSetup.isPending && (
              <p role="status" className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                認証アプリの確認コードを入力すると有効化できます。
              </p>
            )}
          </form>
        </div>
      </div>
    );
  }

  // --- 1. 既定の表示(有効/無効の状態) ------------------------------------------
  return (
    <div className="max-w-md">
      <h1 className="text-base font-semibold">MFA設定</h1>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
        パスワードに加えて、認証アプリの確認コードを求めることでアカウントの安全性を高めます。
      </p>

      <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {user?.mfa_enabled ? (
          <>
            <p className="text-sm">
              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-xs text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                有効
              </span>
            </p>
            <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
              ログイン画面で「この端末を記憶する」を選ぶと、記憶されている間はMFAコード入力を省略できます。
            </p>
            <div className="mt-1 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleRevokeTrustedDevices}
                disabled={revokeTrustedDevices.isPending}
                className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:hover:bg-slate-800"
              >
                {revokeTrustedDevices.isPending ? "解除中…" : "信頼済み端末をすべて解除"}
              </button>
              <button
                type="button"
                onClick={() => setDisableOpen(true)}
                className="rounded border border-red-300 px-3 py-1.5 text-sm text-red-700 hover:bg-red-50 dark:border-red-800 dark:text-red-400 dark:hover:bg-red-950"
              >
                MFAを無効化
              </button>
            </div>
          </>
        ) : (
          <button
            type="button"
            onClick={() => setup.mutate(undefined, { onError: (error) => toast.showError(error) })}
            disabled={setup.isPending}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {setup.isPending ? "準備中…" : "設定する"}
          </button>
        )}
      </div>

      {disableOpen && (
        <ConfirmDialog
          open
          title="MFAを無効化しますか"
          confirmLabel="無効化する"
          destructive
          busy={disable.isPending}
          disabledReason={
            disable.isPending
              ? null
              : validateRequired(currentPassword, "現在のパスワード")
          }
          onConfirm={handleDisable}
          onCancel={() => {
            setDisableOpen(false);
            setCurrentPassword("");
          }}
        >
          <label htmlFor="disable-password" className="block text-sm font-medium">
            現在のパスワード
          </label>
          <input
            id="disable-password"
            type="password"
            autoComplete="current-password"
            required
            autoFocus
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          />
        </ConfirmDialog>
      )}
    </div>
  );
}
