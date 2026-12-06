const COMMON_PASSWORDS = new Set([
  'password',
  'password1',
  'password123',
  '12345678',
  '123456789',
  '1234567890',
  'qwerty123',
  'admin123',
  'letmein123',
  'welcome123',
  'morpheus',
  'morpheus123',
]);

/**
 * Evaluates password strength and requirement checks aligned with Django's
 * AUTH_PASSWORD_VALIDATORS (minimum length, non-numeric, similarity, common).
 */
export function evaluatePasswordStrength(password, email = '') {
  const pwd = typeof password === 'string' ? password : '';
  const trimmedEmail = typeof email === 'string' ? email.trim().toLowerCase() : '';
  const localPart = trimmedEmail.includes('@') ? trimmedEmail.split('@')[0] : trimmedEmail;

  const minLength = pwd.length >= 8;
  const hasLetter = /[A-Za-z]/.test(pwd);
  const hasDigit = /\d/.test(pwd);
  const notEntirelyNumeric = pwd.length > 0 && !/^\d+$/.test(pwd);
  const hasUpperAndLower = /[a-z]/.test(pwd) && /[A-Z]/.test(pwd);
  const hasSpecial = /[^A-Za-z0-9]/.test(pwd);
  const notCommon = pwd.length > 0 && !COMMON_PASSWORDS.has(pwd.toLowerCase());
  const emailParts = localPart
    .split(/[._+-]+/)
    .map((p) => p.trim())
    .filter((p) => p.length >= 3);
  if (localPart.length >= 3 && !emailParts.includes(localPart)) {
    emailParts.push(localPart);
  }
  const notSimilarToEmail = emailParts.every((part) => !pwd.toLowerCase().includes(part));

  let score = 0;
  if (minLength) score += 1;
  if (hasLetter && hasDigit) score += 1;
  if (hasUpperAndLower) score += 1;
  if (hasSpecial || pwd.length >= 12) score += 1;
  if (!notCommon || !notEntirelyNumeric) {
    score = Math.min(score, 1);
  }

  let label = 'Enter password';
  if (pwd.length > 0) {
    if (score <= 1) label = 'Weak';
    else if (score === 2) label = 'Fair';
    else if (score === 3) label = 'Good';
    else label = 'Strong';
  }

  const meetsAllRequired =
    minLength &&
    notEntirelyNumeric &&
    hasLetter &&
    hasDigit &&
    notCommon &&
    notSimilarToEmail;

  return {
    score,
    label,
    meetsAllRequired,
    checks: {
      minLength,
      notEntirelyNumeric,
      hasLetterAndDigit: hasLetter && hasDigit,
      hasUpperAndLower,
      hasSpecial,
      notCommon,
      notSimilarToEmail,
    },
  };
}
