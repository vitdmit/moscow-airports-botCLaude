// Отправляет PDF еженедельного отчёта личным сообщением в Session.
// Нужны переменные: SESSION_BOT_SEED (фраза бота), SESSION_TO (Session ID получателя), PDF.
import { Session, ready } from '@session.js/client'
import { BunNetwork } from '@session.js/bun-network'
import { readFile } from 'node:fs/promises'
import { basename } from 'node:path'

const { SESSION_BOT_SEED, SESSION_TO, PDF, WEEK_END } = process.env
if (!SESSION_BOT_SEED || !SESSION_TO) {
  console.log('Секреты Session не заданы, отправку пропускаю')
  process.exit(0)
}
await ready
const session = new Session({ network: new BunNetwork() })
session.setMnemonic(SESSION_BOT_SEED.trim(), 'Бот вылетов')
const name = WEEK_END ? `Вылеты за неделю до ${WEEK_END}.pdf` : basename(PDF)
const file = new File([await readFile(PDF)], name, { type: 'application/pdf' })
await session.sendMessage({ to: SESSION_TO.trim(), text: 'Еженедельный отчёт по вылетам', attachments: [file] })
console.log('Отправлено в Session')
process.exit(0)
