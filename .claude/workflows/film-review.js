export const meta = {
  name: 'film-review',
  description: 'Two independent reviewers look at a finished clinic film: law and quality, and a picky viewer',
  whenToUse: 'After a preview or final film has passed `reel qc`. Run `reel study` and `reel relisten` on it first; see docs/WORKFLOW.md, step 6.',
  phases: [{ title: 'Review', detail: 'law and quality; picky viewer', model: 'sonnet' }],
}

// args: {film, folder, sheets, srt?, relisten?, use?, required?: ["what the client asked for", ...]}
// folder: absolute path of the `reel study` output. The reviewers never get the plan or the reasons behind it.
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
總覽圖：${a.folder}/sheet_01.jpg 到 sheet_${String(a.sheets).padStart(2, '0')}.jpg，全部 ${a.sheets} 張都要用 Read 打開；秒數看 ${a.folder}/study.json
${a.srt ? `字幕：${a.srt}\n` : ''}${a.relisten ? `重新辨識的結果：${a.relisten}\n` : ''}用途：${a.use || '一般貼文'}
不要改任何檔案，不要跑 ffmpeg，不要再派代理。用繁體中文。sheets_read 只列真的打開過的圖。`

const REVIEWERS = [
  {
    key: 'law',
    prompt: `照 docs/WORKFLOW.md 步驟 6「法規與品管」那段題目審這支片。總覽圖已經做好，不必再跑 reel sheet。
${a.required && a.required.length ? `業主要求（逐條核對有沒有做到，沒做到算一定要改）：\n${a.required.map(r => `- ${r}`).join('\n')}\n` : ''}`,
  },
  {
    key: 'viewer',
    prompt: '照 docs/WORKFLOW.md 步驟 6「挑剔觀眾」那段題目看這支片。除了題目，不要讀倉庫裡其他文件。must 一律填 false，除非第 1 秒看不懂、或有一段會讓大多數人滑走。\n',
  },
]

const results = await parallel(REVIEWERS.map(r => () =>
  agent(r.prompt + material, { label: `review:${r.key}`, phase: 'Review', model: 'sonnet', schema: FOUND })))

const points = [], gaps = []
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
