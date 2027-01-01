import { LanguagePicker } from "./LanguagePicker";

/**
 * ログイン前の画面（紹介・認証・マニュアル・404）に置く言語切り替え。
 * ヘッダーを持たない画面でも、読めない言語のまま迷わないようにする。
 */
export function PublicLanguagePicker() {
  return (
    <div className="fixed right-4 top-4 z-20">
      <LanguagePicker />
    </div>
  );
}
