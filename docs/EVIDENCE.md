# 剪輯數字的依據

決定「幾秒、多亮、幾個字」時看的來源。每一條都打開過來源、由另一個代理回頭核對過（2026-12-23）；其中五篇只讀到摘要，列在文末。**「能這樣用」那欄才是可以寫進規則的話；來源沒說的，標「自訂」。** 程式檢查用的門檻在 [QUALITY](QUALITY.md) §1。

## 1. 有來源的

| 題目 | 來源說了什麼 | 能這樣用 | 不能這樣說 |
| --- | --- | --- | --- |
| 開頭 | 347 位 TikTok 使用者的觀看紀錄：24% 在片長前 20% 滑走，45% 看到最後 [1] | 最重要的話放在片長前 20% | 「3 秒內沒抓住就完了」 |
| 前 3 秒 | Instagram 後台把前 3 秒略過算成略過率 [2]；官方建議前 3 秒要有鉤子，不認識你的人也看得懂 [3] | 0–3 秒單獨檢查一次：有畫面、有聲音、看得懂主題 | 「研究證明觀眾在第 3 秒決定」 |
| 高點與結尾 | 174 個效果量的統合分析：事後評價和最強的一刻加結尾相關 r = 0.58，和整段平均差不多；和長度幾乎無關 [4] | 安排一個明確高點，結尾落在正面感受 | 「結尾好就會被轉傳」 |
| 驚訝與快樂 | 實驗：驚訝的強度影響注意，快樂的上升速度影響留下來 [5] | 笑點分開放，情緒往上走 | 任何「第幾秒放笑點」的數字 |
| 幽默 | 369 個相關係數的統合分析：增加注意力與好感，但降低可信度 [6] | 笑點放開頭、結尾和生活情境；講病情時不搞笑（位置是自訂） | 「越好笑越有效」 |
| 換鏡位 | 同一場景內換鏡位越多，喚起和記憶越高 [7] | 訪談用同場景的遠近硬切 | 「每 N 秒一定要切」 |
| 蓋畫面 | 切到無關畫面後，接著的話記得較差 [8] | 蓋的畫面要和那句話有關；重要的話前面不切走 | — |
| 字幕量 | Netflix 繁中規範：每行 16 字、最多 2 行、每秒 9 字 [9] | 每秒不超過 9 字；我們的字比較大，每行最多 14 字（原因見 [QUALITY](QUALITY.md) §1） | 「9 字是最佳值」 |
| 靜音觀看 | 161 人：關掉聲音，理解和投入都下降 [10] | 每句話都要有字幕 | — |
| 對比 | WCAG 2.2：文字 4.5:1；大字 3:1，粗體 14 點（約 18.7 px）以上算大字 [11] | 至少 3:1，用描邊或底條做到；比字幕小的字 4.5:1。字幕是粗體，手機上約 23 px，當成大字（推論，標準沒有給中文字的大小） | — |
| 明暗硬切 | 由很亮切到近全黑會不舒服，落差越大越明顯 [12] | 不從亮畫面直接切到黑卡 | 手機上的門檻數字（沒有人測過） |
| 整套一致 | 識別系統一致的版本，評價和態度較好 [13] | 色、字、版式固定一整套 | 「一致的顏色提升辨識度 80%」 |

## 2. 色彩心理：先看清楚界線

回顧文獻的結論是「還在早期，應用要保守」[14]。所以：

- 不寫「綠色讓病人安心」「某色提升信任幾 %」。
- 選色的理由只有三個：品牌一致、看得清楚、同一種顏色固定代表同一件事（例如警語、笑點、事實）。
- 底色和卡片用同一個色系、靠明暗分層，偏好和和諧感較高 [15]；重點色拉開色相。

## 3. 我們自己量的和自訂的

- **不能突然變暗**：任何鏡頭或卡片的亮度，不低於全片中位數的 0.76 倍。這是量過往期影片得到的最低值，不是研究門檻。
- **人聲一致**（自訂）：每段人聲相差 2 dB 以內。
- **換畫面**（自訂）：每 3–5 秒有一次有意義的變化，同一個鏡頭、同一個框最多 6 秒。這是剪輯判斷，研究只支持「換鏡位有幫助」，沒有給秒數。
- **沒人唸的字停多久**（自訂）：數字和由來見 [QUALITY](QUALITY.md) §1。

## 4. 查過、沒有可靠答案的

- 情緒高峰該放在第幾秒或百分之幾。
- 直式診所訪談片最好多長。
- 30–60 秒 Instagram 影片幾秒切一刀最好。
- 哪種顏色讓台灣觀眾信任診所。

這些只能看自己的後台數據：業主想比較時，同一支片出兩個開頭，比前 3 秒略過率和留存曲線。

## 來源

1. Zannettou 等，CHI 2024（讀的是 arXiv 版）：<https://arxiv.org/pdf/2301.04945>
2. <https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights/>
3. <https://creators.instagram.com/blog/helping-creators-of-all-sizes-break-through>
4. Alaybek 等，Organizational Behavior and Human Decision Processes 170，2022：<https://ideas.repec.org/a/eee/jobhdp/v170y2022ics0749597822000334.html>
5. Teixeira、Wedel、Pieters，Journal of Marketing Research 2012：<https://api.crossref.org/works/10.1509/jmr.10.0207>
6. Journal of the Academy of Marketing Science，線上2008／卷期2009：<https://link.springer.com/article/10.1007/s11747-008-0096-y>
7. Lang、Zhou、Schwartz、Bolls、Potter，Journal of Broadcasting & Electronic Media 2000：<https://api.openalex.org/works/doi:10.1207/s15506878jobem4401_7>
8. Lang 等，Communication Research 1993：<https://api.crossref.org/works/10.1177/009365093020001001>
9. Netflix 官方繁體中文 Timed Text Style Guide：<https://backlothelp.netflix.com/hc/en-us/articles/215994807>
10. Szarkowska 等，PLOS ONE 2024：<https://www.ebi.ac.uk/europepmc/webservices/rest/PMC11458047/fullTextXML>
11. W3C WCAG 2.2：<https://www.w3.org/TR/WCAG22/>
12. Zuena 與 Pytlarz（任職 Dolby），J. Percept. Imaging 2024：<https://library.imaging.org/admin/apis/public/api/ist/website/downloadArticle/jpi/7/0/000401>
13. Kaur 與 Kaur，Journal of Indian Business Research：<https://api.crossref.org/works/10.1108/JIBR-06-2020-0174>
14. A. J. Elliot（美國 University of Rochester），Frontiers in Psychology 2015 迷你回顧：<https://pmc.ncbi.nlm.nih.gov/articles/PMC4383146>
15. 美國 UC Berkeley，48 人，螢幕上的圖形加底色色塊評分，2010 年線上刊登（卷期 2011）：<https://pmc.ncbi.nlm.nih.gov/articles/PMC3037488>

[5]、[6]、[7]、[8]、[13] 只讀到摘要。
