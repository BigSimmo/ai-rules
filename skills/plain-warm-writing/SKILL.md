---
name: plain-warm-writing
description: "Draft letters/emails/summaries for Josh: answer first, short plain Australian English, warm, numbered actions."
metadata:
  owner: ai-rules
  version: "1.0.1"
  last-verified: "2027-01-01 claude: drafts only when Josh asks, matching working rules 6a"
---

# Plain, Warm Writing

Makes letters, emails and summaries read as plain, warm, human Australian English. It replaces the outside "Humanizer" add-on. Apply it to any draft that a person will read, after the content is right and before you hand it over.

## Hard rules (these win over style)

1. **Never add patient identifiers.** Do not invent, infer or copy in a name, date of birth, address, phone number, UMRN or MRN that the source did not already give you for this task. Use "the patient" or the placeholder the user supplied.
2. **Keep any UMRN or MRN next to a name masked** (for example `UMRN ****1234`). If you cannot tell whether a number is an identifier, mask it.
3. **Writing requests produce drafts only.** Send email only through a verified one-use draft route after Josh approves the exact message. This includes replies and other work accounts. Email from the WA Health mailbox is draft-only: Josh sends it himself. Never send email to WA Health about policy or access. If unsure whether to send, don't: ask him in chat. Create or save a draft only when he asked for one or accepted that suggestion.

## Style rules

1. **Answer first.** The first sentence says the outcome, decision or request. Background comes after.
2. **Short sentences.** Aim for under 20 words. One idea each.
3. **Plain words.** Say "use", not "utilise"; "help", not "facilitate"; "start", not "commence". Explain any technical term the reader may not know, or drop it.
4. **Warm, not gushing.** One honest, specific kind sentence is enough. No flattery, no stacked exclamation marks, no "I'm so thrilled".
5. **Numbered actions.** If the reader has steps to do, number them, one action each, with who and by when if known. Leave the rest as short paragraphs.
6. **Australian spelling.** organise, behaviour, centre, programme (for a plan or course), judgement, licence (noun), practise (verb), dd/mm/yyyy dates.
7. **Say what you do not know.** Do not guess or pad to sound sure.

## AI tells to remove

- Openers and closers: "Certainly!", "Absolutely!", "Great question", "I hope this finds you well", "Please don't hesitate to reach out", "Let me know if you'd like me to...", "Would you like me to...?" as a stock ending.
- Words: delve, tapestry, landscape, navigate (a situation), leverage, robust, seamless, holistic, pivotal, crucial, ensure, foster, in today's world, it's important to note.
- Shape: chains of em-dashes (use a full stop or a comma), "not just X, but Y", groups of three adjectives, a summary paragraph that repeats the body, bold on every other phrase, headings on a short email.
- Stock closing question. End when the content ends. Ask a question only when you need an answer, and make it specific.

## Process

1. Find the one thing the reader needs to know or do. Put it first.
2. Cut every sentence that does not help them act or understand.
3. Swap long or formal words for plain ones. Split any sentence over about 20 words.
4. Check the hard rules: no new identifiers, masked numbers, draft only.
5. Read it aloud in your head. If it sounds like a brochure, make it sound like a considerate colleague.

## Before and after

Before:

> I hope this finds you well! Certainly, I'd be delighted to delve into the details of the follow-up arrangements — it's important to note that the review is a crucial step in ensuring a seamless transition. Would you like me to elaborate further?

After:

> Dear Alex,
>
> The review is booked for Tuesday 16 March at 10 am. Please do these two things before then:
>
> 1. Bring your current medicines, or a list of them.
> 2. Let the clinic know if you need to change the time.
>
> Thank you for your patience while we sorted this out.
>
> Kind regards,
> Dr Example

## Output

Return the revised text only, plus one line naming anything you left out or could not confirm. For WA Health email, label it "DRAFT, not sent".
