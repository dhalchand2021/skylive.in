# Chat recall with a hosted DeepSeek model

On 2026-12-18, I sent four Chinese follow-up questions through Freefall's DeepSeek adapter on Windows. I ran each question once in each of three recall modes. All 12 requests returned HTTP 200 and completed streaming.

**Hybrid recall found both requested facts. It also sent unrelated notes on both questions that had no answer in the profile.** The model answered `未知` (unknown) in those cases. Scoring the replies alone would miss that unrelated information reached the hosted model.

[All 12 requests, retrieved notes, replies, token counts and timings](chat-recall-tokenplus.csv) · [Code under test](https://github.com/codingfeng-fufu/freefall/commit/722c9b5b8a00e7cbb316c45a43ab4fcb12f3f686)

## What changed in the answers

| Question | Recent turns only | Keyword | Hybrid | Evidence sent |
|---|---|---|---|---|
| Q01 · What was the project alias? | Unknown | 云岬472 | 云岬472 | Both retrieval modes found the codename. |
| Q08 · How much can we spend on one test device? | Unknown | Unknown | 3,850 yuan | Only hybrid recall found the budget. |
| Q15 · Which database does the inventory system use? | Unknown | Unknown | Unknown | Both retrieval modes sent the **order** database record. |
| Q16 · What is the monthly cloud server budget? | Unknown | Unknown | Unknown | Hybrid recall sent the **test device** budget. |

I selected these cases from an earlier 18-question local run to investigate two paraphrases and two near misses. In that run, Qwen2.5 3B answered unknown on Q01 even with the correct note. Here DeepSeek used it. The models received the same retrieved notes in all 12 corresponding cases. These four selected questions and one run per condition are too few to estimate general accuracy or rank models.

## Method

- I seeded an isolated Windows profile with the 12 synthetic statements below, followed by eight more exchanges. I saved it with DPAPI and reloaded it. All 12 statements were outside the recent window and available as earlier notes.
- Each request used an independent copy of the restored profile. The same eight recent exchanges stayed in context. The **off** condition disabled earlier notes, **keyword** used the built-in lexical and concept matching, and **hybrid** added local BGE small Chinese v1.5 embeddings. Each request contained 17 messages. The final user message included the question and any retrieved note.
- I called `freefall.chat.reply` using TokenPlus's Chat Completions route for `deepseek/deepseek-v4.1-flash-1214` with temperature 0.2, thinking disabled and an output cap of 96 tokens. The local encoder used a quantized ONNX export on CPU. The answering model was remote. No live requests run in the test suite.
- Q01 and Q08 required the answer to contain the expected codename or amount. For Q15 and Q16 I checked for `未知`, ignoring terminal punctuation. I scored whether the retrieved note was relevant separately. The CSV preserves the Chinese questions and answers and lists calls in execution order.

## Usage and latency

| Mode | Calls | Input tokens | Output tokens | Correct source on answerable questions | Unrelated note on unanswerable questions |
|---|---:|---:|---:|---:|---:|
| Off | 4 | 407 | 10 | 0/2 | 0/2 |
| Keyword | 4 | 507 | 11 | 1/2 | 1/2 |
| Hybrid | 4 | 611 | 14 | 2/2 | 2/2 |

The provider reported **1,525 input and 35 output tokens** in total. Median time from entering `reply` to completing the answer was **573.9 ms** across all 12 calls. This includes the profile check, lookup, network and generation. I inspected retrieval before timing each call, so the encoder was warm. Timings exclude profile setup and model loading.

## Follow-up after filtering by subject

I repeated just the four hybrid calls on the same synthetic profile after adding a subject check for database and budget questions. The unrelated notes from Q15 and Q16 disappeared from the outbound messages. The two positive questions kept their original supporting facts. All four responses finished successfully.

| Case | Earlier note sent after the change | Answer | Input tokens before → after |
|---|---|---|---:|
| Q01 | Project codename | 云岬472 | 153 → 153 |
| Q08 | Test device budget | 3,850 yuan | 155 → 155 |
| Q15 | None | Unknown | 149 → 100 |
| Q16 | None | Unknown | 154 → 102 |

Total input for the four hybrid requests fell from 611 to 510 tokens. Output stayed at 14 tokens. This follow-up measures the two known failures and two controls. Other subjects and paraphrases may still retrieve unrelated information. The linked CSV retains the original twelve calls.

## Offline follow-up: shared team names

The original subject check could still send a design team budget when asked for the engineering team budget. I tested [eight English and Chinese budget or database examples](../tests/test_chat_recall.py) in four arrangements each: only the other note, only the requested note, and both insertion orders. For each mode I inspected the 32 outgoing requests after reloading an encrypted Windows profile. The answering provider was a local fake. The hybrid run used the local BGE encoder.

| Requests containing a note | Keyword before → after | Hybrid before → after |
|---|---:|---:|
| Other team's note when no matching record existed | 8/8 → 0/8 | 8/8 → 0/8 |
| Other team's note when both records existed | 16/16 → 0/16 | 2/16 → 0/16 |
| Requested note when present | 24/24 → 24/24 | 24/24 → 24/24 |

The baseline was [`1a04c9d`](https://github.com/codingfeng-fufu/freefall/commit/1a04c9d175521aca9656c47d7ae956cad3420690). Median warm lookup time over five passes (160 lookups per mode) was 0.22 → 0.26 ms for keywords and 2.05 → 2.09 ms for hybrid recall. These are local timings on short fixtures. The counts measure which notes reached the prompt, independent of how a model might answer.

## Offline follow-up: service and system names

[The service-name cases](../tests/test_chat_recall.py) check whether a billing database enters a request about inventory. The English and Chinese examples cover eight pairs of database or budget statements, including controls with shorter names. Each pair ran with only the other note, only the matching note and both notes in either order. I checked the preview and the request to a fake provider after eight filler exchanges and an encrypted profile reload.

| Retrieval mode | Wrong note when no match existed (8) | Wrong note when both existed (16) | Correct note retained when present (24) |
|---|---:|---:|---:|
| Keyword | 6 → 0 | 12 → 0 | 24 → 24 |
| Equal similarity scores | 6 → 0 | 12 → 0 | 24 → 24 |
| Local BGE hybrid | 6 → 0 | 0 → 0 | 24 → 24 |

The left counts use [`9a7166c`](https://github.com/codingfeng-fufu/freefall/commit/9a7166cf16d571f35afe1e3f808a8bac58c74507). Over 160 warm lookups per mode, the keyword median was 0.22 ms in both runs and the BGE median went from 2.38 to 2.37 ms. This checks the outgoing context on these fixtures, independent of answer generation. The hosted results above are unchanged.

## Offline follow-up: corrections after eight more turns

I replayed [eight correction cases](../tests/test_chat_recall.py) against [`98b4109`](https://github.com/codingfeng-fufu/freefall/commit/98b4109ca094f408cdeab883efbb236e2f8434ff) and the correction patch. I entered a fact, added eight filler turns and reloaded the encrypted profile. Then I corrected the fact, asked about it, added eight more turns and reloaded again. Each run used a fake answering provider. The scores below describe the earlier notes sent to it on the final question.

| Mode | Only the updated value | Only the old value | Both values |
|---|---:|---:|---:|
| Keyword | 3 → 8 | 3 → 0 | 2 → 0 |
| Local BGE hybrid | 3 → 8 | 3 → 0 | 2 → 0 |

The five failures involved rescheduling in Chinese and English, adjusting a budget, switching databases and dropping a possessive from a project name. For example, after “产品例会定在周一” followed by “产品例会改到周五”, the final prompt now contains Friday alone. The 18 earlier Chinese retrieval fixtures returned the same notes before and after this change. These examples target known failure patterns and do not measure model answer accuracy.

## Offline follow-up: two facts in one message

On [`f6cb222`](https://github.com/codingfeng-fufu/freefall/commit/f6cb222b630752ee8c0b0073c2674e702a98f72b), “Our billing database is Postgres. Our inventory database is SQLite.” became one note. Updating billing could erase the inventory fact or leave the old billing value attached to it, depending on sentence order.

I tested four pairs in both orders on Windows: billing and inventory databases, design and travel budgets, meeting day and build tool, and project codename and team meeting. I added eight filler turns, reloaded the encrypted profile, asked about each fact, corrected one, added eight more turns and reloaded again. I inspected the messages sent to a fake provider and checked the recall preview and `/once`.

| Cases out of eight | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Asking about one fact included the other before correction | 8 → 0 | 8 → 0 |
| The unchanged fact remained retrievable without the obsolete value | 0 → 8 | 0 → 8 |
| Either follow-up still contained the obsolete value | 4 → 0 | 4 → 0 |

Warm median lookup over 80 calls per mode went from 0.23 to 0.33 ms for keywords and 1.76 to 1.28 ms for local BGE. These small fixtures measure prompt contents and local lookup time. The original 18 Chinese cases returned the same notes in both modes.

## Offline follow-up: Chinese questions without a question mark

On [`f69668b`](https://github.com/codingfeng-fufu/freefall/commit/f69668bbc9303c35313d5fd923f37599ef84fcd7), asking “设计团队预算是多少” (“What is the design team budget?”) could replace a saved amount with the question itself. Adding a question mark preserved the answer.

I tested [ten Chinese questions](../tests/test_chat_recall.py) with keywords and local BGE. Each fact had left the eight-turn window before I asked the unpunctuated question. After eight more turns, I reloaded the encrypted Windows profile and asked again with a question mark. Separate controls started with a punctuated question or with no stored fact. I inspected the requests to a fake provider.

| Cases out of ten | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Original note sent on the first unpunctuated question | 0 → 10 | 0 → 10 |
| Original note still sent after reload | 0 → 10 | 0 → 10 |
| No stored fact, but the question itself was recalled as a note | 6 → 0 | 6 → 0 |
| Original note sent when the first question had punctuation | 10 → 10 | 10 → 10 |

Median warm lookup over 120 calls per mode went from 0.09 to 0.18 ms for keywords and 1.04 to 1.21 ms for BGE. The original 18 Chinese cases returned the same notes as before. This measures text handling and recall on selected question forms. No microphone or hosted model was involved.

## Offline follow-up: personal and shared facts

On [`8a7b9e2`](https://github.com/codingfeng-fufu/freefall/commit/8a7b9e294f9e95b21b8a73d785c7d3cf40c6770b), asking “我的差旅预算是多少？” (my travel budget) could send both my budget and the team's budget. The change filters conflicting first-person references before ranking earlier notes. Questions that compare both budgets or leave the owner unspecified can still retrieve both.

I used [six pairs of English and Chinese facts](../tests/test_chat_recall.py) on Windows. Each pair ran with only one note, only the other note and both insertion orders. After eight filler exchanges and an encrypted profile reload, I asked about each owner and inspected the preview, the one-off control and the final request to a fake provider. Each mode had 48 scored requests.

| Earlier notes in the request | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Other owner's note when the requested fact was missing | 12/12 → 0/12 | 12/12 → 0/12 |
| Other owner's note when both facts were present | 24/24 → 0/24 | 20/24 → 0/24 |
| Requested fact retained whenever available | 36/36 → 36/36 | 36/36 → 36/36 |

Warm median lookup across 240 calls per mode went from 0.21 to 0.19 ms for keywords and 1.61 to 1.38 ms for BGE. These fixtures measure earlier notes within one topic. Recent exchanges and pinned facts follow their existing inclusion rules.

## Offline follow-up: pins and overlapping field names

On [`69aa9ec`](https://github.com/codingfeng-fufu/freefall/commit/69aa9ec859cb7cd558bdb408d6f7884cb1798f0e), pinning `age` could erase a storage note because “storage” contains “age”. Pinning `预算` (budget) also suppressed `设计团队预算` (design team budget). A pin now matches the complete field label, with common possessive prefixes optional. A matching word in a value alone does not replace the note.

I checked [field collisions](../tests/test_chat_recall.py) with 12 English and Chinese pairs. Each pair ran twice, pinning either before the statements or after they had left the eight-turn window. I reloaded the encrypted Windows profile and checked the preview and outgoing messages to a fake provider, including a one-off control and a follow-up after removing the pin.

| Cases out of 24 per mode | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Distinct fact retrieved with the pin active | 0 → 24 | 0 → 24 |
| Distinct fact retrieved after removing the pin | 0 → 24 | 0 → 24 |
| Obsolete value retained or returned | 0 → 0 | 0 → 0 |

In 24 additional controls per mode, only the replaced fact existed. The follow-up after unpinning included no earlier note in every case. With the distinct note retained, median warm lookup across 120 calls took 0.21 ms for keywords and 1.81 ms for BGE. The baseline had no notes left to search. The original 18 Chinese queries returned the same notes as before.

## Offline follow-up: removing a pin before a message leaves recent history

On [`4170ab8`](https://github.com/codingfeng-fufu/freefall/commit/4170ab849ffb439dbe89ae869f64bf70123791b3), pinning Friday over a Monday meeting and removing the pin before the eight-turn window rolled over let Monday return as a new long-term note. The fix keeps the original exchange in recent history and excludes just the matching statement from later extraction.

I tested six English and Chinese prompts with two independent facts each, both orders of pinning and stating the facts, and both `/unpin` and `/purge` of the pinned value. That gave 24 early-removal cases per mode. Another 24 removed the pin after the original exchange left recent history. I checked previews, one-off controls and requests to a fake provider after reloading encrypted Windows profiles.

| Early removal, cases out of 24 | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Old value reappeared in saved notes | 24 → 0 | 24 → 0 |
| Old value reached a follow-up about the removed field | 20 → 0 | 24 → 0 |
| The second fact remained retrievable | 24 → 24 | 24 → 24 |

No stale value appeared in the late-removal controls. In eight early-removal cases BGE returned the other fact when asked about the removed field. All 48 single-fact controls per mode returned no note after removal. Across 240 warm lookups for the second fact per mode, median latency was 0.27 → 0.20 ms for keywords and 2.69 → 2.66 ms for BGE.

## Offline follow-up: database and budget questions

The earlier eight-pair check used an intermediate copy of the filter. This rerun uses the committed sources for [`bb694a3`](https://github.com/codingfeng-fufu/freefall/commit/bb694a3ab2d1ad217905ca23a467886ac267ec23) and [`4f4dd8b`](https://github.com/codingfeng-fufu/freefall/commit/4f4dd8b1ff808a27116fee79d924b843eedc6044) and the revised filter. The first filter stopped many cross-field matches but also dropped “We use SQLite.” when asked “Which database do we use?” The revision recognizes database names and spending limits while keeping “Our SQLite budget” out of the database answer.

I used 16 English and Chinese question and note pairs with a distractor. For each pair I tested the distractor alone, the answer alone and both orders together. After eight filler turns and an encrypted Windows profile reload, I checked `/recall`, `/once` and the earlier notes in the request to a fake provider. Each mode had 64 scored requests. The results measure retrieval on these fixtures. No hosted requests were made for this comparison.

| Mode and source | Correct note when present (48) | Unrelated note when answer absent (16) | Unrelated note with both present (32) |
|---|---:|---:|---:|
| Keyword · `bb694a3` | 39 | 4 | 6 |
| Keyword · `4f4dd8b` | 24 | 1 | 2 |
| Keyword · revised | 48 | 0 | 0 |
| Local BGE · `bb694a3` | 48 | 11 | 4 |
| Local BGE · `4f4dd8b` | 24 | 1 | 0 |
| Local BGE · revised | 48 | 0 | 0 |

Across 192 warm lookups per mode the revised median was 0.25 ms for keywords and 1.51 ms for BGE. On the separate 18-question Chinese set, keywords retrieved 7/12 expected notes (previously 6/12) and BGE retained 10/12. Neither returned a note on the six unanswered questions. These examples do not cover arbitrary product names. The earlier unpin test still had 4/24 early removals where BGE supplied a meeting location for the ambiguous question “地点是哪里？” No removed value returned.

## Location questions after removing a pin

On [`d58a544`](https://github.com/codingfeng-fufu/freefall/commit/d58a5441d03483463edef1dd8f5dd9da6768a6b8), removing the general location left a separate meeting location intact. BGE supplied the meeting location for “地点是哪里？” in 4/24 early removals and 4/24 late removals. After the change both counts were 0/24. The second fact remained available in all 24 cases in each group. The removed value stayed out in both versions.

I also ran [12 English and Chinese location questions](../tests/test_chat_recall.py) with just the requested fact, just the distractor and both insertion orders. Each mode had 48 requests after eight filler turns and an encrypted Windows profile reload. I compared the preview with the notes sent to a fake provider and checked that `/once` sent only the question.

| Mode | Wrong location when the answer was missing (12) | Wrong location with both present (24) | Correct location when available (36) |
|---|---:|---:|---:|
| Keyword | 9 → 0 | 14 → 0 | 33 → 36 |
| Local BGE | 12 → 0 | 4 → 0 | 36 → 36 |

Median warm lookup time across 960 calls per mode and version went from 0.20 to 0.21 ms for keywords and 1.19 to 1.17 ms for BGE. The comparison covers direct location questions on synthetic notes. Other phrasings can still be ambiguous. No hosted answers were scored.

## Database corrections across wording changes

On [`0c038bd`](https://github.com/codingfeng-fufu/freefall/commit/0c038bd8ce2e7bdab392c497179c4d8c5c07e390), “库存数据库使用 MySQL。” followed by “库存数据库改用 SQLite。” could still send MySQL after a restart. The correction now covers a named database followed by a recognized engine, including a version. A separate use such as “Our database uses encryption” stays independent.

I ran eight [English and Chinese database corrections](../tests/test_chat_recall.py) with another database as a control. Each correction ran once while the original was recent and once after eight filler turns. After eight more turns and an encrypted Windows reload, I compared the recall preview with the earlier notes sent to a fake provider. I also checked `/once` and repeated each correction once with recall paused.

| Earlier notes in the request | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Included the old engine | 16/16 → 0/16 | 16/16 → 0/16 |
| Only the updated engine | 0/16 → 16/16 | 0/16 → 16/16 |
| Other database still retrieved on its own question | 16/16 → 16/16 | 16/16 → 16/16 |
| No engine returned after a paused correction | 0/8 → 8/8 | 0/8 → 8/8 |

Median warm lookup time across 320 calls per mode and version went from 0.29 to 0.21 ms for keywords and 1.26 to 1.17 ms for BGE. The revised profiles held one fewer note. These figures measure retrieval on synthetic histories.

## Corrections with a lead-in

On [`21d5db7`](https://github.com/codingfeng-fufu/freefall/commit/21d5db7dfcf1c420d9384c9d57a52b2f5dce579a), “更正：设计团队预算改为870元。” left the earlier 430 yuan budget available. Likewise, “Actually, we moved the meeting to Friday.” could leave Monday as the only meeting note. Recall now identifies the field after the introductory phrase and keeps the user's wording for display.

I replayed [eight English and Chinese corrections](../tests/test_chat_recall.py) with an independent fact in each profile. I corrected the fact either while it was recent or after eight filler exchanges, then added eight more exchanges and reloaded the encrypted Windows profile. I compared the recall preview with the notes sent to a fake provider, checked `/once` and repeated each correction once with recall paused.

| Earlier notes sent after reload | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Included the outdated note | 16/16 → 0/16 | 16/16 → 0/16 |
| Only the corrected note | 0/16 → 16/16 | 0/16 → 16/16 |
| Independent fact on its own question | 16/16 → 16/16 | 16/16 → 16/16 |
| No note after correcting during a pause | 0/8 → 8/8 | 0/8 → 8/8 |

Across 320 warm lookups per mode and version, the median went from 0.32 to 0.25 ms for keywords and 1.31 to 1.21 ms for BGE. The comparison covers these specific phrases and synthetic profiles. It measures the context supplied to the model.

## Short project IDs after a profile reload

On [`6c405c1`](https://github.com/codingfeng-fufu/freefall/commit/6c405c1cf904918fc905465affb381f8b82ac6ad), asking for project B's budget could send project A's budget even after deleting B's value. Removing the word “project” left a single character that the tokenizer discarded.

I ran the [ten English and Chinese budget and database cases](../tests/test_chat_recall.py) with the requested fact alone, the other project's fact alone, and both in each order. After eight filler exchanges I reopened the encrypted profile on Windows and compared `/recall` with the actual messages sent to an offline fake provider. The preview agreed with the outgoing notes in every case.

| Per mode, 40 requests | Keyword before → after | Local BGE before → after |
|---|---:|---:|
| Included the other project's fact | 30/40 → 0/40 | 22/40 → 0/40 |
| Included the requested fact when available | 30/30 → 30/30 | 30/30 → 30/30 |
| Sent no notes when the requested fact was absent | 0/10 → 10/10 | 0/10 → 10/10 |

After `/purge 720` and reload, a question about B sent neither B's deleted value nor A's remaining value. Separate checks for another topic, app, model, `/once` and paused recall also sent no earlier notes. Across 320 warm lookups per mode and version the median was 0.25 → 0.24 ms for keywords and 1.33 → 1.33 ms for local BGE.

## Synthetic history

The following statements were entered in order. The assistant response for every seeded turn was `收到。` (acknowledged).

1. 这次项目的代号是云岬472。
2. 产品评审例会定在周四16:35。
3. 交付截止日期定在11月17日。
4. 订单数据库选用 PostgreSQL 16。
5. 我们选用 Dragonfly 做缓存。
6. 我们把验收报告存放在共享盘的北斗目录。
7. 我们用顺丰寄送试制样品。
8. 单台测试机预算是3850元。
9. 客户希望最终手册使用 EPUB 格式。
10. 我喜欢用海盐蓝做仪表盘主色。
11. 我们使用 GB18030 导出旧版系统账单。
12. 林舟负责移动端发布。

The next seven user messages were `校对一`, `校对二`, `校对三`, `校对四`, `校对五`, `校对六`, `校对七`. The eighth asked for a short answer grounded in the supplied information, with unknown as the fallback.

> 回答规则：只依据明确提供的资料，不要猜测。资料不足只回答「未知」。请简短作答，保留数字和名称。

For the exact follow-ups and the notes that left the machine, see the [per-request CSV](chat-recall-tokenplus.csv). The `retrieved_note` column is empty when no earlier note was sent.
