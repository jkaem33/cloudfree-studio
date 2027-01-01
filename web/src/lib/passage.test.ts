import { describe, expect, it } from 'vitest'
import { chatTools as de } from '../i18n/de/chatTools'
import { chatTools as en } from '../i18n/en/chatTools'
import { corrected, looseConditions, lostConditions, lostLimits, newNumbers, otherDuties, passageAt, passageFrom, passageRequest, rejoined, turned, undoubled } from './passage'

const text = '# Title\n\nThe first sentence. The second one.\n'

it('takes whole words, and the whole text when nothing is marked', () => {
  const cut = (start: number, end: number) => text.slice(...passageAt(text, start, end))
  const at = text.indexOf('first')
  expect(cut(at + 2, at + 8)).toBe('first sentence')
  expect(cut(at + 8, at + 2)).toBe('first sentence')
  expect(cut(at - 1, at + 6)).toBe('first')
  expect(cut(3, 3)).toBe(text.trim())
  expect(cut(7, 9)).toBe(text.trim()) // only blank lines
})

it('marks the passage in its surroundings', () => {
  const at = text.indexOf('first')
  expect(passageRequest(text, at, at + 5)).toBe('# Title\n\nThe <passage>first</passage> sentence. The second one.\n')
})

it('takes only the new passage from the answer', () => {
  expect(passageFrom('  new words\n', 'old')).toBe('new words')
  expect(passageFrom('Here it is: <passage>new words</passage> Done.', 'old')).toBe('new words')
  expect(passageFrom('new words</passage>', 'old')).toBe('new words')
  expect(passageFrom('```markdown\nnew\n```', 'old')).toBe('new')
  expect(passageFrom('```js\nnew()\n```', '```js\nold()\n```')).toBe('```js\nnew()\n```')
})

describe('numbers that were not there', () => {
  it('finds them, each once and as they are written', () => {
    expect(newNumbers('Wir liefern am 14.03.2026 um 9:30 Uhr, spätestens am 14.03.2026.', 'Wir liefern am 14. März.')).toEqual(['14.03.2026', '9:30'])
    expect(newNumbers('It costs 1,500 euros.', 'It costs 15 euros.')).toEqual(['1,500'])
  })

  it('takes the same number in another form for the same', () => {
    const known = 'Am 3. Mai kommen drei Leute um 09:00 Uhr und zahlen 1.000 Euro. Elf bleiben, eine geht.'
    expect(newNumbers('3 Leute, 11 bleiben, 1 geht. 9 Uhr, 3.5., 1000 Euro oder 1,000 Euro', known)).toEqual(['3.5']) // a month as a number is not known
    expect(newNumbers('Two of the 12', 'twelve')).toEqual([])
  })

  it('does not take the numbers of a list for facts', () => {
    expect(newNumbers('Schritte:\n1. Öffnen\n2. Lesen\n   3) Schließen\n7. Mai: Ende', 'Öffnen, lesen, schließen')).toEqual(['7'])
  })

  it('stays fast with a long text', () => {
    const long = '1.'.repeat(200_000)
    const start = performance.now()
    newNumbers(long, '1 '.repeat(50_000))
    newNumbers(' '.repeat(200_000), '9'.repeat(200_000))
    expect(performance.now() - start).toBeLessThan(5000)
  })
})

it('sees when a passage lost its only negation, or got one', () => {
  expect(turned('Der Mieter darf nicht untervermieten.', 'Der Mieter darf untervermieten.')).toEqual({ gone: 'nicht' })
  expect(turned('Zahlen Sie keinen Vorschuss.', 'Zahlen Sie einen Vorschuss.')).toEqual({ gone: 'keinen' })
  expect(turned('You can’t cancel.', 'You can cancel.')).toEqual({ gone: 'can’t' })
  expect(turned('Sie dürfen hier rauchen.', 'Sie dürfen hier nicht rauchen.')).toEqual({ added: 'nicht' })
  expect(turned('Das geht nicht ohne Antrag.', 'Ohne Antrag geht es nicht.')).toEqual({})
  // the same in words that hold a "not" inside
  expect(turned('Rauchen verboten.', 'Sie dürfen hier nicht rauchen.')).toEqual({})
  expect(turned('Unless you write to us, we renew.', 'If you do not write to us, we renew.')).toEqual({})
  expect(turned('Sie dürfen erst nach der Prüfung fahren.', 'Vor der Prüfung dürfen Sie nicht fahren.')).toEqual({})
  expect(turned('Sie dürfen nicht rauchen.', 'Rauchen ist verboten.')).toEqual({})
  expect(turned('Sie müssen nicht zahlen.', 'Sie müssen nur zahlen.')).toEqual({ gone: 'nicht' })
  // only whole words, and "No. 5" is a number
  expect(turned('Das gilt nicht nur für Mieter.', 'Das gilt nur für Mieter.')).toEqual({ gone: 'nicht' })
  // a word with a "not" inside explains it only if it is new on that side
  expect(turned('Sie müssen das nicht zahlen. Ihr Widerspruch wurde abgelehnt.', 'Sie müssen das zahlen. Ihr Widerspruch wurde abgelehnt.')).toEqual({ gone: 'nicht' })
  expect(turned('Der Rabatt gilt nur heute. Hunde sind erlaubt.', 'Der Rabatt gilt nur heute. Hunde sind nicht erlaubt.')).toEqual({ added: 'nicht' })
  for (const [before, after] of [['No refund unless the event is cancelled.', 'You get your money back only if it is cancelled.'], ['Die Kündigung ist unwirksam.', 'Die Kündigung gilt nicht.'],
    ['Bei Nichtzahlung sperren wir.', 'Wenn Sie nicht zahlen, sperren wir.'], ['Nicht nur der Antrag, auch der Beleg fehlt.', 'Der Antrag und der Beleg fehlen.'], ['Parking is free of charge.', 'You do not have to pay.']]) {
    expect(turned(before, after)).toEqual({})
  }
  expect(turned('Vernichten Sie die Niederschrift No. 5 im Norden.', 'Weg damit.')).toEqual({})
})

describe('conditions that may be gone', () => {
  const lease = 'Der Mieter darf untervermieten, sofern der Vermieter zustimmt.'

  it('sees one that became a duty, and names it as it stands in the text', () => {
    expect(lostConditions(lease, 'Der Vermieter muss zustimmen. Dann darf der Mieter untervermieten.')).toEqual(['sofern der Vermieter zustimmt'])
    expect(lostConditions('You may leave, provided that you have paid.', 'You must pay. You may leave.')).toEqual(['provided that you have paid'])
    expect(lostConditions('Unless you object, we renew.', 'We renew. You can object.')).toEqual(['Unless you object'])
    // of two it names those whose word is gone; which one became the "wenn" it cannot tell
    expect(lostConditions('Wir zahlen, wenn Belege da sind, es sei denn, die Frist ist um.', 'Belege müssen da sein. Wir zahlen nicht, wenn die Frist um ist.')).toEqual(['wenn Belege da sind'])
    expect(lostConditions(`Wir zahlen, wenn ${'alles und '.repeat(20)}passt.`, 'Wir zahlen.')[0]).toMatch(/^wenn alles .{50,75} …$/)
  })

  it('takes other words for the same', () => {
    for (const same of ['Der Mieter darf nur untervermieten, wenn der Vermieter zustimmt.', 'Stimmt der Vermieter zu? Dann darf der Mieter untervermieten.', 'Ohne Zustimmung darf der Mieter nicht untervermieten.']) {
      expect(lostConditions(lease, same)).toEqual([])
    }
    expect(lostConditions('Falls Sie krank sind, melden Sie sich.', 'Sollten Sie krank sein, melden Sie sich.')).toEqual([])
    expect(lostConditions('If you have paid, you may leave.', 'Whoever has paid may leave.')).toEqual([])
    const credit = 'Vorbehaltlich einer Prüfung erhöhen wir den Kredit.'
    expect(lostConditions(credit, 'Wir prüfen das. Ist alles gut, erhöhen wir den Kredit.')).toEqual([])
    expect(lostConditions(credit, 'Ist alles gut? Wir prüfen das, und wir erhöhen den Kredit.')).toHaveLength(1)
  })

  it('goes by the words of the condition, not only by the number of them', () => {
    const job = 'Eine Nebentätigkeit darf er nur aufnehmen, wenn die Arbeitgeberin zuvor schriftlich zugestimmt hat. Sie hat zuzustimmen, es sei denn, die Arbeit leidet.'
    expect(lostConditions(job, 'Er darf eine Nebentätigkeit nur aufnehmen. Die Arbeitgeberin muss zuvor schriftlich zustimmen. Sie muss zustimmen, außer wenn die Arbeit leidet. Wenn er fragt, antwortet sie.'))
      .toEqual(['wenn die Arbeitgeberin zuvor schriftlich zugestimmt hat'])
    // "bei" and "when" in other sentences hide nothing, and the dot of a number ends nothing
    expect(lostConditions('Sie bekommen Geld, falls Ihr Einkommen unter 30.000 Euro liegt.', 'Sie bekommen das Geld bei uns. Ihr Einkommen liegt unter 30.000 Euro.')).toEqual(['falls Ihr Einkommen unter 30.000 Euro liegt'])
    expect(lostConditions('We pay the loan if the check is successful.', 'We pay the loan. The check is successful. We tell you when.')).toEqual(['if the check is successful'])
    expect(lostConditions('Nur mit Zustimmung des Arztes darf sie mehr nehmen.', 'Der Arzt muss zustimmen. Sie darf mehr nehmen.')).toHaveLength(1)
  })

  it('knows the forms of plain language', () => {
    for (const [before, after] of [['Wenn Sie absagen möchten, rufen Sie an.', 'Möchten Sie absagen? Rufen Sie an.'], ['Wenn es regnet, ist das Fest in der Halle.', 'Regnet es, feiern wir in der Halle.'],
      ['Wenn Sie umziehen, teilen Sie uns die Adresse mit.', 'Ziehen Sie um, schreiben Sie uns die Adresse.'], ['If you are under 18, a parent must sign.', 'Are you under 18? A parent must sign.'],
      ['Soweit erforderlich, werden Daten verarbeitet.', 'Wir nutzen nur so viele Daten, wie nötig.']]) expect(lostConditions(before, after)).toEqual([])
  })

  it('knows conditions in other words, and what only looks like one', () => {
    for (const [before, after, gone] of [
      ['Bei Zahlungsverzug dürfen wir kündigen.', 'Wir dürfen kündigen.', 1],
      ['Sollten Sie verhindert sein, sagen Sie bitte ab.', 'Sagen Sie bitte ab.', 1],
      ['Should you require assistance, call the front desk.', 'Call the front desk.', 1],
      ['We share your data only with your consent.', 'We share your data. You agree to this.', 1],
      ["You may cancel provided you give 30 days' notice.", "You may cancel. You must give 30 days' notice.", 1],
      ['Wir zahlen, falls Sie vor dem 1. Januar 2027 eingezogen sind.', 'Wir zahlen. Sie sind vor dem 1. Januar 2027 eingezogen.', 1],
      ['Erst nach der Zahlung liefern wir.', 'Vor der Zahlung liefern wir nicht.', 0],
      ['We provided you with a form. The services provided the basis.', 'You got a form. The services were the basis.', 0],
      ['Should I pay? We will see.', 'Do I have to pay? We will see.', 0],
      ['Bei uns zahlen Sie nichts.', 'Sie zahlen hier nichts.', 0],
      ['Falls Sie Nachfragen haben, rufen Sie an.', 'Rufen Sie an.', 0],
      ['Falls Sie Rückfragen haben, rufen Sie uns an.', 'Haben Sie Fragen? Rufen Sie uns an.', 0],
    ] as const) expect([before, lostConditions(before, after).length]).toEqual([before, gone])
    expect(lostConditions('Wir zahlen, falls Sie vor dem 1. Januar 2027 eingezogen sind.', 'Wir zahlen.')).toEqual(['falls Sie vor dem 1. Januar 2027 eingezogen sind'])
  })

  it('leaves alone what is no condition', () => {
    expect(lostConditions('Es wäre schön, wenn Sie antworten. Die Bearbeitung Ihres Falls dauert.', 'Bitte antworten Sie. Es dauert.')).toEqual([])
    expect(lostConditions('Even if it rains, we go. Wir gehen auch wenn es regnet.', 'We go. Wir gehen.')).toEqual([])
    expect(lostConditions('Wenn Sie Fragen haben, rufen Sie an.', 'Rufen Sie an.')).toEqual([])
    expect(lostConditions('Die Wennigser Halle ist der Notfallsanitäter Ziel.', 'Ein Ziel.')).toEqual([])
  })

  it('stays fast with a long text', () => {
    const start = performance.now()
    for (const long of ['wenn '.repeat(40_000), 'provided '.repeat(20_000), ' '.repeat(200_000), '.'.repeat(200_000)]) lostConditions(long, long.slice(9))
    expect(performance.now() - start).toBeLessThan(5000)
  })
})

describe('conditions in a sentence of their own', () => {
  const found = (after: string, before = '') => looseConditions(before, after).map(({ text, turned }) => [text, turned])

  it('names them with the sentence they came from, and says where that turns the meaning round', () => {
    expect(found('Wir geben nichts weiter. Das gilt nur, wenn Sie zustimmen. Oder wenn ein Gesetz es verlangt. Fragen Sie uns.'))
      .toEqual([['Wir geben nichts weiter. Das gilt nur, wenn Sie zustimmen. Oder wenn ein Gesetz es verlangt.', true]])
    expect(found('You may leave. This is only if you have paid.')).toEqual([['You may leave. This is only if you have paid.', false]])
    expect(found('We do not pay. Unless you told us.')).toEqual([['We do not pay. Unless you told us.', true]])
    expect(found('Wir löschen die Daten. Das passiert sofort. Es sei denn, ein Gesetz verbietet es.'))
      .toEqual([['Wir löschen die Daten. Das passiert sofort. Es sei denn, ein Gesetz verbietet es.', false]])
  })

  it('also where each sentence has a line of its own, and in other words', () => {
    expect(found('Wir sagen nichts.\nDas machen wir nur, wenn Sie zustimmen.\n\nEs regnet.')).toEqual([['Wir sagen nichts.\nDas machen wir nur, wenn Sie zustimmen.', true]])
    expect(found('Sie zahlt höchstens 600 Euro. Es gilt nur, wenn sie schuld ist.')).toHaveLength(1)
    expect(found('Das sind höchstens 600 Euro. Das gilt nur, wenn sie schuld ist. Und nur, wenn ein Missbrauch droht.')).toEqual([['Das sind höchstens 600 Euro. Das gilt nur, wenn sie schuld ist. Und nur, wenn ein Missbrauch droht.', false]])
    // twice "not" is right
    expect(found('Wir zeigen keine Fotos. Das gilt nur dann nicht, wenn beide Eltern zustimmen.')).toEqual([[expect.any(String), false]])
    expect(found('Wir zeigen keine Fotos. Das gilt nur, wenn die Eltern nicht zustimmen.')).toEqual([[expect.any(String), true]])
    expect(found('We tell nobody. We only do this if you agree.')).toHaveLength(1)
    expect(found('We tell nobody. This applies only when you agree.')).toHaveLength(1)
  })

  it('become one sentence each where the model wrote one', () => {
    const after = 'Wir geben nichts weiter. Das gilt nur, wenn Sie zustimmen.\n\nSie zahlen. Es sei denn, Sie sind krank.'
    const places = looseConditions('', after)
    expect(rejoined(after, places, '<1>Wir geben nichts weiter, außer wenn Sie zustimmen.</1>\n<2>Sie zahlen, außer wenn Sie krank sind.</2>'))
      .toBe('Wir geben nichts weiter, außer wenn Sie zustimmen.\n\nSie zahlen, außer wenn Sie krank sind.')
    // no condition, still apart, two lines, or much more than was asked for
    for (const bad of ['', 'Sie müssen zustimmen.', 'Wir geben nichts weiter. Das gilt nur, wenn Sie zustimmen.', 'Wenn ja,\nja.', `Wenn ${'sehr '.repeat(60)}gut.`]) {
      expect(rejoined(after, places, `<1>${bad}</1>`)).toBe(after)
    }
  })

  it('leaves alone what is no such sentence', () => {
    for (const fine of ['Sie zahlen. Wenn Sie krank sind, zahlen wir.', 'Das gilt nur, wenn Sie zustimmen.', '- Wir zahlen nicht.\n- Das gilt nur, wenn Sie krank sind.',
      'Sie dürfen hier nicht parken. Das dürfen Sie nur, wenn Sie einen Ausweis haben.', 'You may not park here. This is allowed only if you have a permit.', 'It rains. It is cheaper if you book now.',
      'You must pay. This applies even if you are ill.', 'Sie zahlen. Das gilt auch, wenn Sie krank sind.', 'You pay. If it rains we pay.', 'Er geht. Das Finanzamt kann warten, wenn Sie schreiben.']) {
      expect(found(fine)).toEqual([])
    }
    expect(found('Wir gehen. Das gilt nur, wenn es regnet.', 'Alle gehen. Das gilt nur, wenn es regnet.')).toEqual([])
  })

  it('stays fast with a long text', () => {
    const start = performance.now()
    for (const long of ['Das gilt. '.repeat(20_000), 'Oder wenn er. '.repeat(20_000), '. '.repeat(100_000), ' '.repeat(200_000)]) looseConditions('', long)
    expect(performance.now() - start).toBeLessThan(5000)
  })
})

it('sees a "may" that became a "must", and the other way round', () => {
  const before = 'Die Mieterin ist berechtigt, die Kaution in drei Raten zu zahlen. Der Antrag ist bis Freitag einzureichen.'
  expect(otherDuties(before, 'Die Mieterin muss die Kaution in drei Raten zahlen. Sie müssen den Antrag bis Freitag abgeben.')).toEqual(['Die Mieterin muss die Kaution in drei Raten zahlen.'])
  expect(otherDuties(before, 'Die Mieterin darf die Kaution in drei Raten zahlen. Sie können den Antrag bis Freitag abgeben.')).toEqual(['Sie können den Antrag bis Freitag abgeben.'])
  expect(otherDuties('You may park here, but you must pay.', 'You may park here. You must pay.')).toEqual([])
  expect(otherDuties('You may not give them any food.', 'You must not give them any food.')).toEqual([])
  expect(otherDuties('Sie müssen die Gebühr nicht zahlen.', 'Sie dürfen die Gebühr nicht zahlen.')).toEqual(['Sie dürfen die Gebühr nicht zahlen.'])
  const start = performance.now()
  // another sentence still says what somebody may do, and "nur … nicht nach" both allows and forbids
  expect(otherDuties('Die Verwaltung darf Dinge im Flur entfernen, nachdem sie den Besitzer zur Räumung aufgefordert hat.', 'Die Verwaltung darf Dinge im Flur entfernen. Sie muss den Besitzer vorher zur Räumung auffordern.')).toEqual([])
  expect(otherDuties('Elektrogrills dürfen nur im Sommer und nicht nach 22 Uhr benutzt werden.', 'Elektrogrills dürfen nur im Sommer benutzt werden. Du darfst sie nicht nach 22 Uhr benutzen.')).toEqual([])
  expect(otherDuties('Kann ein Kind nicht zum Unterricht kommen, müssen die Eltern das Sekretariat informieren.', 'Wenn ein Kind nicht zum Unterricht kommt, müssen die Eltern das Sekretariat informieren.')).toEqual([])
  otherDuties('You may go there. '.repeat(200), 'You must go there. '.repeat(200))
  otherDuties('ist '.repeat(20_000), 'You must go. '.repeat(20_000))
  lostConditions('Wir zahlen, wenn Belege vorhanden sind. '.repeat(90), 'Belege sind vorhanden. '.repeat(150))
  expect(performance.now() - start).toBeLessThan(5000)
})

it('misses the small words that limit a promise', () => {
  const limits = (before: string, after: string) => lostLimits(before, after).map(({ word }) => word)
  expect(limits('Keeping pets is subject to the written approval of the committee.', 'You may keep pets if the committee approves.')).toEqual(['written'])
  expect(limits('Keeping pets is subject to the written approval of the committee.', 'You may keep pets if the committee agrees in a letter.')).toEqual([])
  expect(limits('Wir behalten einen Teil der Kaution ein, soweit Schäden bestehen.', 'Wir behalten einen Teil der Kaution ein, wenn es Schäden gibt.')).toEqual(['soweit'])
  expect(limits('Sie zahlen höchstens 50 Euro und warten mindestens 3 Tage.', 'Sie zahlen nicht mehr als 50 Euro und warten 3 Tage oder mehr.')).toEqual([])
  expect(limits('Wagen dürfen im Flur stehen, soweit der Weg frei bleibt.', 'Wagen dürfen im Flur stehen, wenn der Weg frei bleibt.')).toEqual([])
  expect(limits('Take no more than two pills.', 'Do not take more than two pills.')).toEqual([])
  expect(limits('Agree in writing beforehand.', 'Agree in writing beforehand.')).toEqual([])
  expect(limits('Außer den Eltern dürfen nur benannte Personen das Kind abholen.', 'Nur benannte Personen dürfen das Kind abholen.')).toEqual(['Außer'])
  expect(limits('He is taller as far as I know.', 'He is taller.')).toEqual([])
})

it('takes out a sentence that the next one says again with more', () => {
  expect(undoubled('We do not refund the fee. We do not refund the fee unless we cancel.\nBye.', '')).toBe('We do not refund the fee unless we cancel.\nBye.')
  expect(undoubled('We do not refund the fee. We do not refund the fees of others.', '')).toBe('We do not refund the fee. We do not refund the fees of others.')
  const before = 'Everything will be fine. Everything will be fine, he said.'
  expect(undoubled(before, before)).toBe(before)
})

describe('the corrections of the model', () => {
  const text = 'Pay Ann. Ben must agree.\n\nShe said “now”. It costs $5 (net).'
  const fix = (wrong: string, right: string) => `no longer a condition\n<wrong>${wrong}</wrong>\n<right>${right}</right>\n`

  it('go into the places it names, and nothing else changes', () => {
    expect(corrected(text, fix('Pay Ann. Ben must agree.', 'Pay Ann if Ben agrees.'))).toBe('Pay Ann if Ben agrees.\n\nShe said “now”. It costs $5 (net).')
    expect(corrected(text, fix('Pay Ann.\nBen must agree', 'Pay Ann if Ben agrees.') + fix('She said "now".', 'She said $& “later”.'))).toBe('Pay Ann if Ben agrees.\n\nShe said $& “later”. It costs $5 (net).')
    expect(corrected(text, fix('“It costs $5 (net).”', ''))).toBe('Pay Ann. Ben must agree.\n\nShe said “now”.')
    // one place inside another: the larger one counts
    expect(corrected(text, fix('Ben must agree.', 'Ben agrees.') + fix('Pay Ann. Ben must agree.', 'Pay Ann if Ben agrees.'))).toMatch(/^Pay Ann if Ben agrees\.\n/)
  })

  it('can be none', () => {
    expect(corrected(text, ' <none/> ')).toBe(text)
    expect(corrected(text, fix('Pay Ann.', 'Pay Ann.'))).toBe(text)
  })

  it('change no longer number or word, and leave nothing behind', () => {
    expect(corrected('It costs 150 euros. A month that is 50 euros.', fix('50 euros', '60 euros'))).toBe('It costs 150 euros. A month that is 60 euros.')
    const list = 'Rules:\n- No smoking\n- No drinks\n- No food'
    for (const wrong of ['No drinks', '- No drinks']) expect(corrected(list, fix(wrong, ''))).toBe('Rules:\n- No smoking\n- No food')
    expect(corrected('You pay. That is a lot. Thanks.', fix('That is a lot', ''))).toBe('You pay. Thanks.')
    expect(corrected('One.\n\nTwo.\n\nThree.', fix('Two.', ''))).toBe('One.\n\nThree.')
    expect(corrected('One. Two.\n\nThree.', fix('Two.', ''))).toBe('One.\n\nThree.')
    expect(corrected('That is good and expensive.', fix('and expensive', ''))).toBe('That is good.')
    expect(corrected('That works. He laughed.', fix('"That works"', '"that fails"'))).toBe('That fails. He laughed.')
    expect(corrected('Will you pay soon? Thanks.', fix('Will you pay soon', 'Will you pay now.'))).toBe('Will you pay now. Thanks.')
    expect(corrected('```\nx  = 1\n```\n\nGood.', fix('Good.', 'Better.'))).toBe('```\nx  = 1\n```\n\nBetter.')
  })

  it('may be a piece of a sentence', () => {
    const data = 'We delete your data after six months. We keep it longer only if you agree. The team may see it. They may not share it.'
    expect(corrected(data, fix('We keep it longer only if you agree.', 'unless you have agreed that we may keep it.') + fix('The team may see it.', 'Only the team may see it,')))
      .toBe('We delete your data after six months, unless you have agreed that we may keep it. Only the team may see it. They may not share it.')
    expect(corrected('You pay. That is fine.', fix('You pay.', 'if you are late, you pay.'))).toBe('If you are late, you pay. That is fine.')
    expect(corrected('We pay. That is fine.', fix('We pay.', 'unless you are late.'))).toBe('Unless you are late. That is fine.')
    expect(corrected('Er zahlt alles zurück. Ein Anspruch besteht nicht.', fix('Er zahlt alles zurück.', 'Er zahlt alles zurück;') + fix('Ein Anspruch besteht nicht.', 'ein Anspruch auf mehr besteht nicht.')))
      .toBe('Er zahlt alles zurück. Ein Anspruch auf mehr besteht nicht.')
  })

  it('are none if every line is the same and the whole passage comes back', () => {
    const rules = 'You may leave. You must tell us. We say yes.'
    const whole = fix(rules, 'You are permitted to leave. You have to tell us. We say yes.')
    expect(corrected(rules, 'old: a | new: b | same\nold: c | new: d | same\n' + whole)).toBe(rules)
    expect(corrected(rules, 'old: a | new: b | same\nold: c | new: d | different\n' + whole)).toMatch(/^You are permitted/)
    expect(corrected(rules, 'old: a | new: b | same\n' + fix('You must tell us.', 'You need not tell us.'))).toBe('You may leave. You need not tell us. We say yes.')
  })

  it('count for nothing if they fit nowhere or are none', () => {
    for (const answer of ['', text, `<passage>${text}</passage>`, 'I found no mistake.', fix('Pay Bob.', 'Pay Ann.'), fix('', 'Pay Ann.'), fix('Pay Ann.', 'Pay Bob.') + fix('Pay Eve.', 'x')]) {
      expect(corrected(text, answer)).toBeNull()
    }
    expect(corrected('One is enough. Two is too much.', fix('Two is too much.', '<none/>'))).toBe('One is enough.')
    // a quote that lacks a small word
    expect(corrected('The tenant must not change the locks. He has to ask.', fix('The tenant must not change locks.', 'The tenant must not change the locks unless the landlord agrees.')))
      .toBe('The tenant must not change the locks unless the landlord agrees. He has to ask.')
    // a quote from the passage instead of the new version: what it should say shows the place
    expect(corrected('We pay only if you fell ill. A doctor must confirm it in writing. Send us the form.', fix('We will pay you only under the condition that you fell ill and that a doctor confirms it.', 'We pay only if you fell ill and a doctor confirms it in writing.')))
      .toBe('We pay only if you fell ill and a doctor confirms it in writing. Send us the form.')
    expect(corrected('You pay in May. You pay in June.', fix('You will pay in the summer.', 'x'))).toBeNull()
    // as often as it stands there, one after the other
    expect(corrected('You pay. You pay.', fix('You pay.', 'We pay.') + fix('You pay.', 'They pay.'))).toBe('We pay. They pay.')
    expect(corrected('That is 50,000 euros. That is 50 euros.', fix('That is 50', 'That is 60'))).toBe('That is 50,000 euros. That is 60 euros.')
    // nobody knows which place is meant, or what is left of two that overlap
    expect(corrected('Monday: you pay. Tuesday: you pay.', fix('you pay', 'you do not pay'))).toBeNull()
    expect(corrected('We pay. You are ill. The doctor says so.', fix('We pay. You are ill.', 'We pay if you are ill.') + fix('You are ill. The doctor says so.', 'The doctor says that you are ill.'))).toBeNull()
  })
})

describe.each([['en', en.editor], ['de', de.editor]] as const)('what the model is asked (%s)', (lang, editor) => {
  const has = (text: string, ...words: [string, string][]) => words.forEach(([inEnglish, inGerman]) => expect(text).toContain(lang === 'en' ? inEnglish : inGerman))

  it('keeps the facts, the language and the form, and gives only the text back', () => {
    has(editor.prompt, ['{wish}', '{wish}'], ['Every name, number and date', 'Jeder Name, jede Zahl und jedes Datum'],
      ['Add nothing the passage does not say', 'Füg nichts hinzu, was nicht in der Stelle steht'], ['should get longer', 'Soll sie länger werden'],
      ['Keep the language, the paragraphs, the lists', 'Behalte die Sprache, die Absätze, die Listen'], ['greeting and the closing of a letter stay', 'Anrede und Gruß eines Briefs bleiben stehen'],
      ['where there were none, add none', 'wo keine waren, kommt keine dazu'],
      ['Answer with the new passage only', 'Antworte nur mit der neuen Stelle'])
    // the wish comes before the rules, and a long wish still fits into one step (4,000 characters)
    expect(editor.prompt.indexOf('{wish}')).toBeLessThan(editor.prompt.indexOf('\n- '))
    expect(editor.prompt.length + 2000).toBeLessThan(4000)
  })

  it('says for each button what may change and what stays', () => {
    has(editor.ask.simpler, ['at most about 15 words', 'höchstens etwa 15 Wörtern'], ['one thought per sentence', 'ein Gedanke je Satz'], ['Everyday words', 'Alltagswörter'],
      ['Active voice', 'Aktiv'], ['or shorter', 'oder kürzer'])
    has(editor.ask.formal, ['Change only the choice of words and the form of address', 'Ändere nur die Wortwahl und die Form der Anrede'], ['Add no sentence', 'Füg keinen Satz hinzu'])
    has(editor.ask.shorter, ['with its names, numbers and dates', 'mit ihren Namen, Zahlen und Daten'])
    has(editor.ask.correct, ['word for word', 'Wort für Wort'])
  })

  it('puts the meaning first where sentences are cut or built anew', () => {
    has(editor.prompt, ['who does something and who gets it', 'wer etwas tut und wer etwas bekommt'], ['on what condition', 'unter welcher Bedingung'])
    for (const ask of [editor.ask.shorter, editor.ask.simpler]) {
      has(ask, ['stays the same person', 'bleibt dieselbe Person'], ['“not”, “only”, “if”', '„nicht“, „nur“, „wenn“'], ['do not guess', 'rate nicht'])
    }
  })

  it('keeps a condition and what depends on it in one sentence, against the wish for one thought per sentence', () => {
    has(editor.ask.simpler, ['a condition or an exception and what depends on it are one thought', 'eine Bedingung oder Ausnahme und das, was von ihr abhängt, sind ein Gedanke'],
      ['Never write “This is only if …”', 'Schreib nie „Das gilt nur, wenn …“'], ['never make a duty of it', 'mach nie eine Pflicht daraus'], ['only as much as', 'nur so viel, wie'])
    has(editor.compare, ['between <look> and </look>', 'zwischen <achtung> und </achtung>'],
      ['only if it stands in the same sentence as what depends on it', 'nur, wenn sie im selben Satz steht wie das, was von ihr abhängt'], ['| same or different', '| gleich oder anders'])
    has(editor.hints, ['<look>\n{list}\n</look>', '<achtung>\n{list}\n</achtung>'])
    has(editor.rejoin, ['one single sentence for each number', 'für jede Nummer einen einzigen Satz'], ['“…, unless …”', '„…, außer wenn …“'])
    // its example comes back as it should
    expect(editor.rejoin).toMatch(/<1>[^<]+\. [^<]+<\/1>”? ?[^<]*“?„?<1>[^<.]+\.<\/1>/)
    // only the wrong places come back: a whole passage took long, and was the old one as soon as one sentence was wrong
    for (const mark of ['<wrong>', '</wrong>', '<right>', '</right>', '<none/>']) expect(editor.compare).toContain(mark)
    for (const text of [editor.compare, editor.rejoin, editor.prompt + editor.ask.simpler]) expect(text.length).toBeLessThan(4000)
  })

  it('keeps the greeting and the closing of a letter in the wishes that cut or split sentences', () => {
    // the rule in the general part alone lost "Sehr geehrte Damen und Herren" in most answers; the last words of the wish count most
    for (const ask of [editor.ask.shorter, editor.ask.simpler]) {
      has(ask, ['your version begins with this greeting as well', 'beginnt auch deine Fassung mit dieser Anrede'], ['yours ends with them too', 'endet auch deine damit'])
      expect(ask).toMatch(lang === 'en' ? /yours ends with them too\.$/ : /endet auch deine damit\.$/)
    }
  })

  it('marks an example as one, in a line of its own and without anything that looks like a fact', () => {
    for (const ask of [editor.ask.simpler, editor.ask.formal]) {
      const example = ask.split('\n').find((line) => /^(Example|Beispiel), /.test(line)) ?? ''
      has(example, ['Example, only for the kind of change, nothing of it belongs in your answer:', 'Beispiel, nur für die Art der Änderung, nichts davon gehört in deine Antwort:'])
      expect(example).not.toMatch(/\d|Januar|Montag|Freitag|January|Monday|Friday/)
    }
  })
})
