const TYPO_DOMAINS = {
  'gamil.com': 'gmail.com',
  'gmial.com': 'gmail.com',
  'gmal.com': 'gmail.com',
  'gnail.com': 'gmail.com',
  'gmaill.com': 'gmail.com',
  'gmaul.com': 'gmail.com',
  'gmil.com': 'gmail.com',
  'gimail.com': 'gmail.com',
  'gmsil.com': 'gmail.com',
  'gmail.co': 'gmail.com',
  'gmail.con': 'gmail.com',
  'gmail.cm': 'gmail.com',
  'gmail.om': 'gmail.com',
  'gmail.cpm': 'gmail.com',
  'gmail.vom': 'gmail.com',
  'gmail.xom': 'gmail.com',
  'gmai.com': 'gmail.com',
  'gmail.com.com': 'gmail.com',
  'yaho.com': 'yahoo.com',
  'yahooo.com': 'yahoo.com',
  'yhoo.com': 'yahoo.com',
  'yaoo.com': 'yahoo.com',
  'yahoo.con': 'yahoo.com',
  'yahoo.co': 'yahoo.com',
  'hotmial.com': 'hotmail.com',
  'hotmal.com': 'hotmail.com',
  'hotamil.com': 'hotmail.com',
  'hotmail.con': 'hotmail.com',
  'outlok.com': 'outlook.com',
  'outllok.com': 'outlook.com',
  'outloook.com': 'outlook.com',
  'outlook.con': 'outlook.com',
  'iclod.com': 'icloud.com',
  'icoud.com': 'icloud.com',
  'icloud.con': 'icloud.com',
  'protonmial.com': 'protonmail.com',
  'protonmal.com': 'protonmail.com',
}

const BASIC_EMAIL_RE = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/

export function validateEmailClient(rawEmail) {
  const email = String(rawEmail || '').trim().toLowerCase()
  if (!email || !BASIC_EMAIL_RE.test(email)) {
    return {
      valid: false,
      error: 'Email address is not valid. Please enter a valid email address (example: name@gmail.com).',
    }
  }

  const [localPart, domain] = email.split('@')
  if (TYPO_DOMAINS[domain]) {
    const suggested = `${localPart}@${TYPO_DOMAINS[domain]}`
    return {
      valid: false,
      error: `Email address is not correct. Did you mean '${suggested}'?`,
    }
  }

  return { valid: true, email }
}
