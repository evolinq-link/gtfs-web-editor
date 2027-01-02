import { useState } from "react";

import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { useClearRoutingApiKey, useCurrentUser, useSetRoutingApiKey } from "./useAuth";

/**
 * 経路探索エンジン(GraphHopper)の API キー設定。
 *
 * **利用者ごとの設定。** 1つの鍵を全テナントで共有すると、無料枠・レート
 * 制限を奪い合うため、各自の GraphHopper アカウントで取得した鍵をここで
 * 登録する。キー自体は一度保存すると画面には戻ってこない（書き込み専用。
 * `PasswordPage` と同じ扱い）— 登録済みかどうかだけを表示する。
 *
 * 鍵の登録自体はプラン・役割を問わず誰でもできる（実際に使えるかは別軸）。
 */
export function RoutingKeyPage() {
  const user = useCurrentUser();
  const setKey = useSetRoutingApiKey();
  const clearKey = useClearRoutingApiKey();
  const toast = useToast();

  const [apiKey, setApiKey] = useState("");
  const [clearing, setClearing] = useState(false);

  const display = setKey.error ? describeError(setKey.error) : null;
  const fieldMessages = fieldErrorMap(setKey.error);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setKey.mutate(
      { api_key: apiKey },
      {
        onSuccess: () => {
          setApiKey("");
          toast.showSuccess("API キーを登録しました");
        },
      },
    );
  };

  const handleClear = () => {
    setClearing(true);
    clearKey.mutate(undefined, {
      onSuccess: () => toast.showSuccess("API キーを削除しました"),
      onError: (error) => toast.showError(error),
      onSettled: () => setClearing(false),
    });
  };

  return (
    <div className="max-w-md">
      <h1 className="text-base font-semibold">経路探索エンジンの設定</h1>
      <p className="mt-1 text-sm text-[var(--ui-text-muted)]">
        形状編集の経路探索で使う GraphHopper の API キーです。1 つの鍵を
        全員で共有すると無料枠を奪い合うため、各自の GraphHopper アカウントで
        取得した鍵をここに登録します。
      </p>
      <p className="mt-2 text-sm">
        <a
          href="https://www.graphhopper.com/"
          target="_blank"
          rel="noreferrer"
          className="text-[var(--ui-accent)] hover:underline"
        >
          GraphHopper で API キーを取得する
        </a>
      </p>

      <div className="mt-4 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-4 bg-[var(--ui-surface)]">
        <p className="text-sm">
          現在の状態:{" "}
          {user?.routing_api_key_configured ? (
            <span className="font-medium text-[var(--state-success-text)]">
              設定済み
            </span>
          ) : (
            <span className="font-medium text-[var(--ui-text-muted)]">未設定</span>
          )}
        </p>

        <form onSubmit={handleSubmit} className="mt-3" noValidate>
          <label htmlFor="routing-api-key" className="block text-sm font-medium">
            {user?.routing_api_key_configured ? "API キーを変更" : "API キーを登録"}
          </label>
          <input
            id="routing-api-key"
            type="text"
            autoComplete="off"
            spellCheck={false}
            required
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            aria-invalid={fieldMessages.api_key !== undefined}
            className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
          />
          {fieldMessages.api_key && (
            <p className="mt-1 text-xs text-[var(--state-error-text)]">
              {fieldMessages.api_key}
            </p>
          )}
          {display && (
            <p
              role="alert"
              className="mt-2 rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-sm text-[var(--state-error-text)]"
            >
              {display.message}
            </p>
          )}

          <div className="mt-3 flex justify-end gap-2">
            {user?.routing_api_key_configured && (
              <button
                type="button"
                onClick={handleClear}
                disabled={clearing}
                className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
              >
                {clearing ? "削除中…" : "削除"}
              </button>
            )}
            <button
              type="submit"
              disabled={setKey.isPending || apiKey.trim() === ""}
              className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
            >
              {setKey.isPending ? "保存中…" : "保存"}
            </button>
          </div>
          {apiKey.trim() === "" && !setKey.isPending && (
            <p role="status" className="mt-2 text-right text-xs text-[var(--ui-text-muted)]">
              API キーを入力すると保存できます。
            </p>
          )}
        </form>
      </div>
    </div>
  );
}

export default RoutingKeyPage;
