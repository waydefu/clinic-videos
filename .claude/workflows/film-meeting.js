export const meta = {
  name: 'film-meeting',
  description: 'Nine-seat meeting on a clinic film plan: seven write alone, two opponents attack, the attacked answer once',
  whenToUse: 'Before cutting, when the plan, the measured facts and the checked evidence are written down in one meeting file. The caller is the chair and decides.',
  phases: [
    { title: 'Write', detail: 'seven roles, each alone, only claims with evidence' },
    { title: 'Attack', detail: 'two opponents check the evidence and try to break every claim', model: 'opus' },
    { title: 'Answer', detail: 'the attacked keep, change or withdraw, once' },
  ],
}

// args: {pack, evidence, pictures?: ["path: what it shows", ...]}
// pack: absolute path of the meeting file (facts M, seen S, drafts, questions Q1..). evidence: checked sources, one per line.
const a = args || {}
if (!a.pack || !a.evidence) throw new Error('args must hold pack and evidence')

const CLAIM = {
  type: 'object',
  required: ['key', 'question', 'version', 'decision', 'how', 'evidence', 'basis'],
  properties: {
    key: { type: 'string', description: 'short id, letters and digits, unique in your list' },
    question: { type: 'string', description: 'Q1..' },
    version: { type: 'string', description: '1, 2, 3 or all' },
    decision: { type: 'string', description: 'one sentence, precise' },
    how: { type: 'string', description: 'what to change, at which second, with numbers' },
    evidence: { type: 'array', items: { type: 'string' }, description: 'M1, S:film second, E:attention-1 ...' },
    basis: { type: 'string', enum: ['proven', 'craft'], description: 'proven: the evidence says exactly this; craft: a choice of the trade that evidence does not settle' },
  },
}
const PAPER = {
  type: 'object',
  required: ['claims', 'unconfirmed', 'best_idea'],
  properties: {
    claims: { type: 'array', maxItems: 9, items: CLAIM },
    unconfirmed: { type: 'array', items: { type: 'string' }, description: 'what nobody can know yet, and how to find out' },
    best_idea: { type: 'string', description: 'the one idea you would fight for, in at most three sentences' },
  },
}
const ATTACK = {
  type: 'object',
  required: ['attacks'],
  properties: {
    attacks: {
      type: 'array',
      items: {
        type: 'object',
        required: ['id', 'verdict', 'why'],
        properties: {
          id: { type: 'string', description: 'role/key, exactly as given' },
          verdict: { type: 'string', enum: ['stands', 'evidence does not say this', 'wrong', 'cannot be made', 'breaks a fixed decision', 'conflicts'] },
          why: { type: 'string', description: 'the concrete reason, with evidence or the id it conflicts with; short when it stands' },
          better: { type: 'string' },
        },
      },
    },
  },
}
const ANSWER = {
  type: 'object',
  required: ['answers'],
  properties: {
    answers: {
      type: 'array',
      items: {
        type: 'object',
        required: ['id', 'result', 'why'],
        properties: {
          id: { type: 'string' },
          result: { type: 'string', enum: ['keep', 'change', 'withdraw'] },
          decision: { type: 'string', description: 'the new wording when changed' },
          how: { type: 'string' },
          why: { type: 'string' },
        },
      },
    },
  },
}

const ROLES = [
  { key: 'cut', name: '剪輯導演', model: 'opus', effort: 'high', ask: '三個版本的結構、順序、每段秒數、節奏、運鏡、哪裡停住不動。Q2 Q3 Q4 Q8 Q9 Q10 為主。給得出逐段時間表。' },
  { key: 'law', name: '醫療法規', model: 'opus', effort: 'high', ask: '醫療廣告法規：哪一個字、哪一個畫面、哪一個梗要改或不能用，要加什麼說明、放在哪裡、多久。Q7 Q6 為主。條文只引用證據檔有的。已經定案的事不要再提。' },
  { key: 'mind', name: '觀眾心理', model: 'opus', effort: 'high', ask: '注意力、情緒高低起伏、結尾記憶、幽默和可信。Q2 Q4 Q6 Q10 為主。把「感情」換成量得到的東西：哪幾秒該有高點，用什麼量。' },
  { key: 'look', name: '色彩與版面', model: 'sonnet', effort: 'medium', ask: '顏色、亮度、對比、字的大小與位置、貼圖風格。Q1 Q5 為主。給色碼、倍數、百分比。' },
  { key: 'client', name: '業主（診所）', model: 'sonnet', effort: 'medium', ask: '你是診所：在意品牌認得出來、病人覺得可信、不要輕浮、固定四件都在。三個版本各自哪裡會退件，怎麼改你才會點頭。' },
  { key: 'guest', name: '受訪者', model: 'sonnet', effort: 'medium', ask: '你是片中這個人：哪句話被剪成不是你的意思、哪個梗會讓你或女朋友難堪、哪個畫面你會希望換掉，你自己最喜歡哪一句。' },
  { key: 'thumb', name: '滑手機的觀眾', model: 'sonnet', effort: 'low', ask: '你不認識這間診所，正在滑手機。看草案和圖，逐段說會在第幾秒滑走、為什麼，哪一句會讓你傳給別人。至多 6 條。' },
]
const house = `會議檔：${a.pack}（整份讀）
證據檔：${a.evidence}（一行一條，用 Grep 查代號或關鍵字，不要整份讀）
${(a.pictures || []).map(p => `圖：${p}`).join('\n')}
規則：不改任何檔案，不跑影片程式，不上網，不再派代理。用繁體中文，每條短而準。證據欄只能填會議檔的 M、S 或證據檔的代號。
basis 要誠實：證據原文真的這樣說才填 proven；是我們這一行的判斷就填 craft。證據推不出來的事放 unconfirmed，寫怎麼查得到。寧可少幾條。`

const papers = await parallel(ROLES.map(r => () => agent(
  `你在一場剪片會議裡，角色是「${r.name}」。先自己寫，不知道別人寫什麼。\n${r.ask}\n${house}`,
  { label: `write:${r.key}`, phase: 'Write', model: r.model, effort: r.effort, schema: PAPER })))
const gaps = ROLES.filter((r, n) => !papers[n]).map(r => `${r.name}: no paper`)
const claims = papers.flatMap((p, n) => p ? p.claims.map(c => ({ ...c, id: `${ROLES[n].key}/${c.key}` })) : [])
log(`${claims.length} claims from ${papers.filter(Boolean).length} seats`)

const list = JSON.stringify(claims.map(({ key, ...c }) => c))
const FOES = [
  { key: 'evidence', ask: '你專門查證據：每一條引用的 M、S、代號，去原文對過，說的是不是同一件事、有沒有講過頭、craft 被寫成 proven。' },
  { key: 'film', ask: '你專門找矛盾和做不到的：彼此衝突、秒數加起來不對、素材沒有、違反已定案的事、會讓片子更無聊或更假、觀眾看不懂、做起來太花時間卻看不出差別。' },
]
const attacks = (await parallel(FOES.map(f => () => agent(
  `你在一場剪片會議裡是反對者。${f.ask}\n${house}\n每一條都要給一個 verdict，站得住就寫 stands，不要為反對而反對。\n提案：${list}`,
  { label: `attack:${f.key}`, phase: 'Attack', model: 'opus', effort: 'high', schema: ATTACK })))
).flatMap((r, n) => { if (!r) { gaps.push(`opponent ${FOES[n].key}: no answer`); return [] } return r.attacks.map(x => ({ foe: FOES[n].key, ...x })) })

const hit = attacks.filter(x => x.verdict !== 'stands')
const answers = (await parallel(ROLES.map(r => () => {
  const mine = hit.filter(x => x.id.startsWith(r.key + '/'))
  if (!mine.length) return null
  const ids = new Set(mine.map(x => x.id))
  return agent(
    `你在一場剪片會議裡，角色是「${r.name}」。你的提案被質疑，每條只能回答一次：keep（拿出證據）、change（改寫）或 withdraw（撤回）。對方有理就改，不要硬撐。\n${house}\n你的提案：${JSON.stringify(claims.filter(c => ids.has(c.id)))}\n質疑：${JSON.stringify(mine)}`,
    { label: `answer:${r.key}`, phase: 'Answer', model: r.model, effort: r.effort, schema: ANSWER })
}))).flatMap(x => x ? x.answers : [])

const out = claims.map(c => ({
  ...c,
  attacks: hit.filter(x => x.id === c.id).map(({ id, ...x }) => x),
  answer: answers.find(x => x.id === c.id) || null,
  unchecked: FOES.filter(f => !attacks.some(x => x.foe === f.key && x.id === c.id)).map(f => f.key),
}))
gaps.forEach(g => log(g))
return {
  claims: out,
  open: out.filter(c => c.answer && c.answer.result === 'keep').map(c => c.id),
  ideas: papers.map((p, n) => p && `${ROLES[n].name}：${p.best_idea}`).filter(Boolean),
  unconfirmed: papers.flatMap((p, n) => p ? p.unconfirmed.map(u => `${ROLES[n].name}：${u}`) : []),
  gaps,
}
