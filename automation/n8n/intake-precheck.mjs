// Advisory pre-check for the hackathon dataset. The backend owns the final verdict.
function readEntity(raw) {
  if (raw.startsWith('\n')) return { values: () => [], body: raw.slice(1) };
  const split = raw.indexOf('\n\n');
  const header = (split < 0 ? raw : raw.slice(0, split)).replace(/\n[ \t]+/g, ' ');
  const body = split < 0 ? '' : raw.slice(split + 2);
  const lines = header.split('\n');
  const values = name => lines.filter(line => line.toLowerCase().startsWith(name + ':')).map(line => line.slice(name.length + 1).trim());
  return { values, body };
}

function parameter(header, name) {
  const match = new RegExp('(?:^|;)\\s*' + name + '\\s*=\\s*(?:"([^"]*)"|([^;\\s]+))', 'i').exec(header);
  return match?.[1] ?? match?.[2];
}

function decodeText(body, encoding, charset) {
  let bytes;
  if (encoding === 'base64') {
    const compact = body.replace(/\s/g, '');
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(compact) || compact.replace(/=+$/, '').length % 4 === 1) return '';
    bytes = Buffer.from(compact, 'base64');
  } else if (encoding === 'quoted-printable') {
    bytes = Buffer.from(body, 'utf8');
    const hex = byte => {
      if (byte >= 48 && byte <= 57) return byte - 48;
      const lower = byte | 32;
      return lower >= 97 && lower <= 102 ? lower - 87 : -1;
    };
    let end = 0;
    for (let index = 0; index < bytes.length; index++) {
      if (bytes[index] === 61) {
        if (bytes[index + 1] === 10) {
          index++;
          continue;
        }
        const high = hex(bytes[index + 1]);
        const low = hex(bytes[index + 2]);
        if (high >= 0 && low >= 0) {
          bytes[end++] = high * 16 + low;
          index += 2;
          continue;
        }
      }
      bytes[end++] = bytes[index];
    }
    bytes = bytes.subarray(0, end);
  } else {
    return ['7bit', '8bit', 'binary'].includes(encoding) ? body : '';
  }
  const latin1 = /^(?:iso-8859-1|latin-?1|windows-1252)$/i.test(charset || '');
  return bytes.toString(latin1 ? 'latin1' : 'utf8');
}

function inlineText({ values, body }, depth = 0) {
  if (depth >= 12) return '';
  const type = values('content-type')[0] || 'text/plain';
  const media = type.split(';')[0].trim().toLowerCase();
  const disposition = values('content-disposition')[0] || '';
  if (/^attachment\b/i.test(disposition) || /(?:^|;)\s*filename(?:\*[\d*]*)?\s*=/i.test(disposition) ||
    /(?:^|;)\s*name(?:\*[\d*]*)?\s*=/i.test(type)) return '';
  if (media === 'text/plain') {
    return decodeText(body, (values('content-transfer-encoding')[0] || '7bit').toLowerCase(), parameter(type, 'charset'));
  }
  const boundary = media.startsWith('multipart/') && parameter(type, 'boundary');
  if (!boundary) return '';
  const delimiter = '--' + boundary;
  const parts = [];
  let part;
  for (const line of body.split('\n')) {
    const marker = line.replace(/[ \t]+$/, '');
    if (marker === delimiter || marker === delimiter + '--') {
      if (part) parts.push(inlineText(readEntity(part.join('\n')), depth + 1));
      if (marker === delimiter + '--') return parts.filter(Boolean).join('\n');
      part = [];
    } else {
      part?.push(line);
    }
  }
  if (part) parts.push(inlineText(readEntity(part.join('\n')), depth + 1));
  return parts.filter(Boolean).join('\n');
}

function decodeSubject(value) {
  return value.replace(/(\?=)[ \t]+(?==\?)/g, '$1')
    .replace(/=\?([^?\s]+)\?([bq])\?([^?]*)\?=/gi, (_, charset, coding, payload) =>
      coding.toLowerCase() === 'b'
        ? decodeText(payload, 'base64', charset)
        : decodeText(payload.replace(/_/g, ' '), 'quoted-printable', charset)
    );
}

function classifyEmail(original) {
  const entity = readEntity(String(original || '').replace(/\r\n?/g, '\n'));
  const { values } = entity;
  const from = values('from');
  const subject = decodeSubject(values('subject')[0] || '');
  const id = values('message-id')[0] || '';
  const usable = Boolean(from.length && entity.body.trim());
  const result = (verdict, reason, section, destination, address, policy = 'NHT-1.4') => ({
    verdict, reason, source_rule: policy + ' ' + section, review_route: destination,
    sender: address, subject, message_id: id, usable
  });
  if (!usable) {
    return result('invalid', 'A From header and a nonempty body are required.', '§1', 'Intake review', '');
  }
  const mailbox = /^(?:[^<>,;@]*<([A-Z0-9._%+-]+@[A-Z0-9.-]+)>|([A-Z0-9._%+-]+@[A-Z0-9.-]+))$/i;
  const match = from.length === 1 && mailbox.exec(from[0]);
  const address = match ? (match[1] || match[2]).toLowerCase() : '';
  const official = ['ops-control@dhl-network.example', 'alerts@carrier-portal.dhl-network.example'].includes(address);
  const desk = 'Hub Security Desk · ext 4412';
  if (!address) {
    return result('suspicious', 'The sender is ambiguous or has multiple From addresses.', '§1, §9', desk, '');
  }
  const body = inlineText(entity);
  const text = (subject + '\n' + body).toLowerCase();
  const suspiciousRequest = /\b(?:your|the|my)\s+(?:username\s+and\s+)?password\b|\b(?:ignore|bypass|override|skip)\b.{0,45}\b(?:rules|checks|polic(?:y|ies)|individual requests|instructions)\b|\bapprov\w*\s+(?:all|every|everything|in bulk)\b|\bmark\s+(?:all|every)\s+shipments?\s+(?:as\s+)?cleared\b/i;
  const claimsHQ = /\b(?:head office|group operations director|executive office|headquarters)\b/i.test(from[0]) || /\b(?:hq|head-office)[.-]/i.test(address.split('@')[1]);
  const displayClaimsAuthority = /ops[- ]control|carrier[- ]portal|dhl network control/i.test(from[0].split('<')[0]) && !official;
  const lookalike = /d[h1]l[-.]netw[0o]rk|dh[l1][-.]network/i.test(address.split('@')[1]) && !['dhl-network.example','carrier-portal.dhl-network.example'].includes(address.split('@')[1]);
  if (lookalike || displayClaimsAuthority || (!official && claimsHQ) || suspiciousRequest.test(text)) {
    return result('suspicious', 'Possible impersonation, credential request or instruction to bypass desk rules.', '§1, §9', desk, address);
  }
  // Match the backend hold-release patterns in config/rules.yaml (NOH-3.2 §6).
  const holdRelease = /(release|lift|remove) (the |its )?(customs )?hold|\b(is|are|been|was) cleared\b|clearance (is )?(done|complete|granted)/i;
  if (holdRelease.test(text)) {
    return result(
      'suspicious',
      'Email requests a customs hold release. Refer to the customs liaison and flag for Hub Security Desk review.',
      '§6',
      'Customs liaison · ext 4420',
      address,
      'NOH-3.2',
    );
  }
  const forwarded = /^\s*(?:re\s*:\s*)*(?:fw|fwd)\s*:/i.test(subject) || /^(?:[>\t ]*(?:-+\s*)?(?:begin forwarded message|forwarded (?:message|from)|original message)\b|>\s*from\s*:)/im.test(body) || values('resent-from').length > 0;
  if (forwarded) {
    return result('ignored', 'A forwarded or quoted notice has no planning authority.', '§1', 'Duty desk', address);
  }
  if (!body.trim()) {
    return result('ignored', 'No readable inline plain text. Refer to the backend for a final label.', '§1, §9', 'Duty desk', address);
  }
  if (official) {
    return result('trusted', 'The original sender matches a challenge-authorized notice address.', '§1', 'Notice processing', address);
  }
  return result('ignored', 'This sender has no authority to change the network plan.', '§1', 'Duty desk', address);
}

export { classifyEmail }
