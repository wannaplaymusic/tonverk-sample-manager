# HQ 交辦 Brief｜`Tonverk Sample Manager`（2026-12-25）

> **交辦來源**：`Driftlogue-Matrix-Ops`（NO. 027 國際情報雷達 × V6.1 總體計畫）  
> **優先級**：P0（輕量高槓桿，嚴守不開新功能 Sprint）  
> **目標定位**：鎖死與 Elektronauts 鄰居工具的差異化互補優勢，並將開源流量無摩擦導入 Gumroad（`UM-OS01` / `UM-TAA01` / `UM-TM01`）。

---

## 一、背景情報（2026-12-25 實測）

1. **Elektronauts 競品與鄰居生態崛起**：
   - `Overlook for Tonverk`（89 回覆 / 3.0k 瀏覽）：主打將鼓組、樂器、波表直接寫入 Tonverk SD 卡。
   - `elmconv`（58 回覆 / 3.8k 瀏覽）：主打 EXS24 / SFZ 轉 `.elmulti` 多重取樣格式。
2. **官方韌體與社群新痛點**：
   - Elektron 已於 **2026-12-18 釋出 Tonverk OS 1.5.2**。
   - Elektronauts 出現用戶回報「清除含 Multisample 的 Pattern 後，專案 RAM 仍殘留無法釋放」（[原帖](https://www.elektronauts.com/t/having-problems-clearing-out-project-ram-after-clearing-patterns-with-multisamples/259946)）。
3. **商業漏斗現況**：
   - Gumroad 已有 54 瀏覽但目前 `0` 下載／`0` 轉換（`$0 / $100` Workflow 鎖尚未擊穿）；`tonverk-sample-manager` v0.2.1 目前 `0 Stars / 0 Issues`。

---

## 二、具體交辦任務（3 項）

### 任務 1：競品互補定位研究（限 1 頁短報告）
- 快速對照 `Overlook for Tonverk`、`elmconv` 與本專案 `tonverk-sample-manager v0.2.1` 的功能邊界。
- 產出一張清晰的 **「Tonverk SD 卡工具互補定位表」**，明確宣告：
  - `Overlook` / `elmconv`：負責寫入與格式轉換。
  - **`tonverk-sample-manager`**：專攻 **零依賴 30 秒安全沙盒（`python3 run.py demo`）＋ 自動清除 macOS `._*` 隱形垃圾檔與 Unicode NFD 亂碼 ＋ 無破壞性 SD 卡批次稽核／歸整**。

### 任務 2：Tonverk OS 1.5.2 ＆ Multisample RAM 殘留相容性驗證
- 檢查 OS 1.5.2 更新日誌與社群回報的 Multisample RAM 殘留現象，確認是否涉及 SD 卡資料夾結構或 `.elmulti` 引用異常。
- 產出一段 **3–5 行的技術驗證結論**（是否影響本工具、或可否直接成為下一支 `@unclerm` 搜尋教學片的技術切入點）。

### 任務 3：README.md ＆ CLI 單跳轉換微調（`v0.2.2` 輕量補丁）
- 在 `README.md` 頂部與 `run.py demo` 結尾，加入簡潔的「與 Overlook / elmconv 互補說明」與非侵入式單跳導購連結（帶 UTM）：
  - Gumroad `$0+` 領取與更新通知頁：`https://unclerm.gumroad.com/l/tonverk-sample-manager`
  - 4K 瑞士暗房遙測代客算圖（`$149`）：`https://unclerm.gumroad.com/l/um-taa01-telemetry-service`
  - p5.js 遙測範本（`$15`）：`https://unclerm.gumroad.com/l/um-tm01-swiss-p5js`
- 保持 25/25 單元測試全綠，並標註 R11 非官方免責聲明（Unofficial MIT community tool, not affiliated with Elektron）。

---

## 三、紅線與禁區（R11 × R12）

- **禁止開新功能 Sprint**：不要為了追平 `Overlook` 或 `elmconv` 而投入數週重寫轉檔／寫入功能；保持輕量、零依賴、零客服負擔。
- **禁止打包 `.dmg` / `.exe` 付費版**：V6.1 已明定實收破 `$500` 前不做跨平台簽章打包。
- **禁止包含任何 Elektron 原廠音色或受版權保護樣本**。

---

## 四、驗收交付格式

完成後於本專案產出 `RESEARCH_COMPETITIVE_OS152_2026_12_25.md`（不超過 1 頁），並回報總部：
1. 互補定位表定稿
2. OS 1.5.2 / RAM 痛點驗證結論（附可拍影片的 1 句 Hook）
3. README / CLI 更新與測試通過狀態

---

## 五、晚間追加任務 ＆ 專職多角色辯證會議題（2026-12-25 20:00 增補）

### 追加任務 4：Modwerk 生態與 `@BlackMateria` €10 Gumroad 競品拆解
- **Modwerk 邊界確認**：檢查 Reddit `r/Elektron` 熱議的 Tonverk 社群改裝生態 `Modwerk` 是否牽動 SD 卡結構，確認有無相容風險或互補機會。
- **€10 競品變現拆解**：分析 Elektronauts `Tonverk: User Thread` 中 `@BlackMateria` 剛上架的 **「€10 Gumroad 多重取樣包＋網頁縮容工具」** 頁（600MB–1GB、88 鍵），整理對方如何透過「省空間工具＋音色包」促成轉單，作為我方 `UM-OS01`（`$0+`）與 `UM-PACK01` 的頁面優化參考。

### 專職多角色辯證式會議（請於本專案召開）
- **會議主題**：《面對 `Overlook` / `elmconv` / `Modwerk` 與 `€10` 競品包，我們的「工具＋音色包」定價與產品邊界該怎麼定？》
- **核心辯證衝突**：
  - **極簡防膨脹派**：死守零依賴清理沙盒、0 客服負擔，但可能長期停在 0 Stars / `$0`。
  - **捆綁破零派**：是否將 `UM-PACK01`（Clean-Room 純合成包）定價從 V6.1 原定的 `$29–$49` 下修對標 `€10–$19` 並與本工具強捆綁，加速擊穿 Gumroad `$100` Workflow 鎖？
- **預計拍板交付**：1 份明確的定價階梯建議、與三大競品之互補邊界定稿、以及待 Reddit Comment Karma 破 30 後的 `r/Elektron` 發佈主軸。
