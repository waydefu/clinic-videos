export const meta = {
  name: 'study-films',
  description: 'Look through reference films frame by frame (reel study folders) and note how they are made',
  whenToUse: 'More than three reference films to learn from. Run `reel study` on each film first; see docs/STUDY.md.',
  phases: [
    { title: 'Look', detail: 'three readers unless args.readers says otherwise, the films shared out by number of sheets', model: 'sonnet' },
    { title: 'Look again', detail: 'only for sheets a reader left out', model: 'sonnet' },
  ],
}

// args: {films: [{name, folder, sheets}], focus?, readers?: 1-4}  folder: absolute path with study.json and sheet_01.jpg ...
const films = (args && args.films) || []
if (!films.length || films.some(f => !f.name || !f.folder || !(f.sheets > 0))) {
  throw new Error('args.films must be [{name, folder, sheets}, ...]; run `reel study` on every film first')
}

const at = { type: 'number', description: 'second in the film' }
const NOTES = {
  type: 'object',
  required: ['films'],
  properties: {
    films: {
      type: 'array',
      items: {
        type: 'object',
        required: ['name', 'sheets_read', 'opening', 'beats', 'techniques', 'dull', 'ending', 'do_not_copy', 'unsure'],
        properties: {
          name: { type: 'string' },
          sheets_read: { type: 'array', items: { type: 'integer' }, description: 'numbers of the sheets you really opened' },
          opening: { type: 'string', description: 'seconds 0-3: what is seen, what is said, which question stays open' },
          beats: { type: 'array', items: { type: 'object', required: ['from', 'to', 'what'], properties: { from: at, to: at, what: { type: 'string' } } } },
          techniques: {
            type: 'array',
            items: {
              type: 'object',
              required: ['at', 'what_you_see', 'why_it_works'],
              properties: { at, what_you_see: { type: 'string' }, why_it_works: { type: 'string' } },
            },
          },
          dull: { type: 'array', items: { type: 'object', required: ['from', 'to', 'why'], properties: { from: at, to: at, why: { type: 'string' } } } },
          ending: { type: 'string', description: 'last line, last picture; does it lead back into the first second?' },
          do_not_copy: { type: 'array', items: { type: 'string' } },
          unsure: { type: 'array', items: { type: 'string' } },
        },
      },
    },
  },
}

const job = list => `你在學短影音怎麼做。照 docs/STUDY.md 的 §1、§2（第 2 到 4 點）看下面的影片，用繁體中文寫筆記。

${list.map(f => `- ${f.name}：資料夾 ${f.folder}，先讀 study.json，再用 Read 打開 ${f.only ? f.only.map(n => `sheet_${String(n).padStart(2, '0')}.jpg`).join('、') : `sheet_01.jpg 到 sheet_${String(f.sheets).padStart(2, '0')}.jpg，全部 ${f.sheets} 張`}`).join('\n')}

- 每張總覽圖由左到右、由上到下，第一格是第 0 格；每一格的秒數 = study.json 裡那張圖的 from + 第幾格 × every。
- 逐格比較：字換了嗎、框變了嗎、變暗了嗎、多了什麼圖、誰入鏡。不要只看第一格和最後一格。
- 只寫看得到的。聲音只能從 study.json 的數字和逐字稿推測，推測要寫明。逐字稿是機器聽的，會有錯字，以畫面上的字為準。
- 手法要具體到別人能照做：第幾秒、放什麼、放哪裡、停多久。「節奏明快」這種話不要寫。
- 醫療類的片，療效保證、前後比較、分數變化放進 do_not_copy。
- sheets_read 只列你真的打開過的圖。不要改任何檔案，不要跑 ffmpeg，不要再派代理。${args.focus ? `\n- 特別注意：${args.focus}` : ''}`

// Share the films out so that every reader has about as many sheets to look at.
const readers = Array.from({ length: Math.min(films.length, Math.max(1, Math.min(4, args.readers || 3))) }, () => [])
const load = list => list.reduce((n, f) => n + f.sheets, 0)
for (const f of [...films].sort((a, b) => b.sheets - a.sheets)) {
  readers.sort((a, b) => load(a) - load(b))[0].push(f)
}
log(`${films.length} films, ${load(films)} sheets, ${readers.length} readers`)

const missing = (f, notes) => {
  const seen = new Set(notes.filter(n => n.name === f.name).flatMap(n => n.sheets_read))
  return Array.from({ length: f.sheets }, (_, n) => n + 1).filter(n => !seen.has(n))
}

const notes = await pipeline(
  readers,
  (list, _, n) => agent(job(list), { label: `look:${list.map(f => f.name).join('+')}`, phase: 'Look', model: 'sonnet', schema: NOTES })
    .then(r => (r ? r.films : [])),
  async (found, list) => {
    const left = list.map(f => ({ ...f, only: missing(f, found) })).filter(f => f.only.length)
    if (!left.length) return found
    log(`not looked at yet: ${left.map(f => `${f.name} ${f.only.join(',')}`).join('; ')}`)
    const more = await agent(job(left), { label: `again:${left.map(f => f.name).join('+')}`, phase: 'Look again', model: 'sonnet', schema: NOTES })
    return [...found, ...(more ? more.films : [])]
  },
)

const all = notes.filter(Boolean).flat()
return {
  notes: all,
  not_looked_at: films.map(f => ({ name: f.name, sheets: missing(f, all) })).filter(f => f.sheets.length),
  reminder: 'Leads, not findings: open the frames of the three most important techniques of every film before you write them down.',
}
