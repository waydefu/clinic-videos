export const meta = {
  name: 'film-review',
  description: 'Two independent reviewers look at a finished clinic film: law and quality, and a picky viewer',
  whenToUse: 'After a preview or final film has passed `reel qc`. Run `reel study` and `reel relisten` on it first; see docs/WORKFLOW.md, step 6.',
  phases: [{ title: 'Review', detail: 'law and quality; picky viewer', model: 'sonnet' }],
}

// args: {film, folder, sheets, srt, required: ["what the client asked for", ...], relisten?, use?, post?}
// post: absolute path of the text that is published with the film; it is advertising too.
// folder: absolute path of the `reel study` output. srt: FILM.srt, or FILM.heard.srt when the captions are part of the picture;
// leave it out only for a film in which nobody speaks. The reviewers never get the plan or the reasons behind it.
const a = args || {}
if (!a.film || !a.folder || !(a.sheets > 0)) {
  throw new Error('args must hold film, folder and sheets; run `reel study FILM -o FOLDER` first')
}

const FOUND = {
  type: 'object',
  required: ['sheets_read', 'points', 'remembers'],
  properties: {
    sheets_read: { type: 'array', items: { type: 'integer' }, description: 'numbers of the sheets you really opened' },
    points: {
      type: 'array',
      items: {
        type: 'object',
        required: ['at', 'must', 'what', 'rule', 'fix'],
        properties: {
          at: { type: 'number', description: 'second in the film' },
          must: { type: 'boolean', description: 'true: has to be changed; false: advice' },
          what: { type: 'string', description: 'what is seen or read there, quoted' },
          rule: { type: 'string', description: 'the rule it breaks, or why a viewer would leave' },
          fix: { type: 'string' },
        },
      },
    },
    remembers: { type: 'string', description: 'one sentence: what stays after watching' },
  },
}

const material = `影片：${a.film}
總覽圖：${a.folder}/sheet_01.jpg 到 sheet_${String(a.sheets).padStart(2, '0')}.jpg，全部 ${a.sheets} 張都要用 Read 打開。由左到右、由上到下，第一格是第 0 格；每一格的秒數 = ${a.folder}/study.json 裡那張圖的 from + 第幾格 × every。
${a.srt ? `說了什麼、在第幾秒：${a.srt}\n` : ''}用途：${a.use || '一般貼文'}
不要改任何檔案，不要跑 ffmpeg，不要再派代理。用繁體中文。每一點寫秒數和具體改法。sheets_read 只列真的打開過的圖，沒看到的不要寫。`

const REVIEWERS = [
  {
    key: 'law',
    prompt: `你負責找出這支診所影片違反法規和做錯的地方。先讀 docs/MEDICAL-ADS-TW.md 的「第 86 條」「前後對比」「放進 brief 的檢查項目」，再看完整支片，對照字幕逐條找：

- 法規：療效保證、最高級；前後或去年今年的比較（字、數據、照片、對話截圖都算；同一件事的以前和現在也算）；訪問者替病人下的結論；價格優惠；路人或不相干的小孩入鏡、個資；警語有沒有完整出現 2 秒以上，而且看得清楚。
- 說的話：訪問者的話寫成受訪者說的；字幕和重新辨識的結果不符；比較的兩邊不是同一類事情，或沒寫清楚各是什麼。
- 畫面：logo 或健保標章左右顛倒、橫幅或標誌有一段不見了、字蓋到臉（封面照客戶的版型時除外）、舊字殘影、錯字、沒人唸出來的字停不到 2 秒（6 個字以內、片長又到上限時，1.5 秒可以）。
- 業主的每一條要求有沒有做到。

病人同意書不用查，那是診所的事。違反法規、做錯、沒做到業主要求的，must 填 true；其他建議填 false。rule 寫違反哪一條。
${a.required && a.required.length ? `業主要求：\n${a.required.map(r => `- ${r}`).join('\n')}\n` : ''}${a.relisten ? `重新辨識的結果：${a.relisten}\n` : ''}${a.post ? `貼文文案：${a.post}。用 Read 打開，照同樣的法規逐句查，也要和影片說的一樣、有警語；at 填 0，what 寫「貼文：」加原句。\n` : ''}`,
  },
  {
    key: 'viewer',
    prompt: `你在手機上滑短影音，不認識這間診所。只看成片的總覽圖和字幕，不要讀倉庫裡的文件。想這些問題：第 1 秒知道在講什麼嗎？第幾秒會滑走，為什麼？哪一段重複或太慢？哪一句最想轉傳？有沒有字來不及讀？有示意圖的話，指得出講的是哪個部位、說得出為什麼會有那個困擾嗎？哪裡像廣告、哪裡像 AI 做的？

只列最重要的 5 點。must 一律填 false，除非第 1 秒看不懂，或有一段會讓大多數人滑走。
`,
  },
]

const results = await parallel(REVIEWERS.map(r => () =>
  agent(r.prompt + material, { label: `review:${r.key}`, phase: 'Review', model: 'sonnet', schema: FOUND })))

const points = [], gaps = []
if (!a.srt) gaps.push('no srt: nobody compared the words')
if (!a.post) gaps.push('no post text: nobody checked the words published with the film')
if (!(a.required && a.required.length)) gaps.push('no "required": nobody checked what the client asked for')
REVIEWERS.forEach((r, n) => {
  const got = results[n]
  if (!got) { gaps.push(`${r.key}: no answer, this review was not done`); return }
  const left = Array.from({ length: a.sheets }, (_, k) => k + 1).filter(k => !got.sheets_read.includes(k))
  if (left.length) gaps.push(`${r.key}: did not open sheets ${left.join(', ')}`)
  points.push(...got.points.map(p => ({ from: r.key, ...p })))
})
gaps.forEach(g => log(g))
points.sort((x, y) => y.must - x.must || x.at - y.at)
return { must: points.filter(p => p.must), advice: points.filter(p => !p.must), remembers: results.map((r, n) => r && `${REVIEWERS[n].key}: ${r.remembers}`).filter(Boolean), gaps }
