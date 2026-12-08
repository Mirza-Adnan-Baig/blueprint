# User guide: the document assistant

The document assistant answers questions about your documents: invoices,
price lists, stock lists, contracts, reports, scans. It reads the file,
and when you ask for a number it **calculates** it from the data instead
of guessing. Everything runs on a computer in the office; nothing goes to
the internet.

---

## Getting started

1. Open the address you were given in your browser, for example
   `http://192.168.1.50:3000`. It only works in the office network.
2. Log in with your email and password. Change the password the first
   time: click your name (bottom left) → **Settings** → **Account**.
3. Click **New Chat**.
4. Attach a file: click **+** in the message box → **Upload Files**, or
   drag the file into the window.
5. Type your question and press Enter.

A grey status line shows what's happening ("Reading document",
"Calculating the answer"). The first question of the day can take a
minute; after that answers usually come in seconds. Large scans take
longer, because every page has to be read.

---

## What you can attach

| Works | Examples |
|---|---|
| PDF, including scans and PDFs made of several documents | invoices, contracts, delivery notes |
| Excel `.xlsx` / `.xls`, also with several sheets and several tables per sheet | price lists, stock lists |
| CSV | exports from other systems |
| Word `.docx`, PowerPoint `.pptx` | reports, presentations |
| Photos and scans `.jpg`, `.png`, `.tiff` | a photo of a printed table |

Old formats (`.doc`, `.ppt`, `.odt`, Apple Numbers, ...) can't be read.
Open them and save as `.docx`, `.xlsx` or PDF first; the assistant tells
you if this is needed. Password-protected files must be unlocked first.

---

## How to ask

Ask the way you'd ask a colleague, in **German or English**. The answer
comes in the language of your question.

- **Numbers:** "Wie hoch ist die Summe netto?", "How many units are in
  Hamburg?", "Welcher Artikel ist am teuersten?"
- **Text:** "Wie lang ist die Kündigungsfrist?", "What does the contract
  say about delivery?" Text answers give the page, for example (S. 3) or
  (p. 3).
- **Overview:** "Was steht in dem Dokument?", "Summarize this in English."
- **A file back:** "Gib mir die Tabelle als Excel-Datei", "Export the
  Hamburg rows as CSV", "Clean up the table and give it back as Excel."
  A "Download:" link appears under the answer; click it.
- **Normal questions** without a document work too, for example help with
  wording an email.

**Follow-up questions** in the same chat don't need the file again. Just
keep asking. The assistant sees the whole chat, with the time of every
message: "Was hatten wir um 10:30 besprochen?" works. Very long chats are
shortened (old answers first), so for something important from hours ago,
quote it again.

**A PDF as Excel, laid out like an example file:** attach both and say
which is which:
- "Mach aus dem Inventurprotokoll eine Excel-Datei. Nimm
  Muster_Differenzliste.xlsx nur als Vorlage für die Spalten."
- "Turn the PDF into Excel, with the columns of my example file."

The rows should come from the PDF, not from the example. The assistant
checks where the rows of the file come from and says it in the answer,
with the number of rows; a file copied from the example is not handed
out. Glance at that line. For the next file: attach it and write "Mach
das gleiche mit dieser Datei." The new file's data is used, with the same
example layout.

**A value looks wrong?** Say which one: "Bei Artikel 72616 steht im PDF 2
Stück, nicht 1." The assistant looks it up again and names the page.

**Several documents in one chat:**
- Without a name, the assistant uses the **most recently attached**
  document.
- Name the file to use another one: "In der Rechnung: wie hoch ist die
  MwSt?"
- Ask about two at once: "Vergleiche die Preise in beiden Listen."
- If it's unclear which one you mean, it asks.
- Every answer says which document it used.

**When an answer shows its working:** number answers end with a short
"Berechnet aus:" / "Calculated from:" line saying which rows were used.
Glance at it when the number matters.

---

## Tips

- One topic per chat. Start a new chat for a new document set; it keeps
  answers clean. A new chat starts with an empty memory. A long chat is remembered all day: the
  assistant keeps notes on its older part and still knows every question asked.
- Be specific with columns or terms that exist in the document:
  "Summe der Spalte Menge" works better than "how much is there".
- For important numbers, check the "Calculated from" line or ask "Welche
  Zeilen hast du dafür verwendet?"
- **Pin** a chat you want to keep (the chat's menu → Pin). Old unpinned
  chats may be cleaned up after some months.
- **Temporary chat** (the dotted circle icon at the top right of a new chat): nothing
  is saved. Good for one-off questions.
- Two models are available next to the message box: **Dokumente
  (Qwen4)** is the default. If an answer seems off, you can try the same
  question with the other one (if you have access to it).

---

## FAQ

**Is my document sent to the internet, ChatGPT or similar?**
No. The AI runs on a computer in the office. Nothing leaves it.

**Who can see my chats?**
You. The administrator can technically read chats. Delete a chat when
you no longer need it (chat menu → Delete).

**The answer says it can't find the document / asks me to upload it
again.**
The document was removed from the assistant's storage (old documents are
cleaned up). Attach the file again in the same chat.

**It answered about the wrong document.**
Name the file in the question ("in der Preisliste ..."). Without a name it
uses the newest one.

**The answer is in English, but I wrote German (or the other way round).**
It follows the language of each question. A very short question like
"Summe?" can be ambiguous; write a full sentence.

**Why are some words in German in an English answer?**
Words from the document are quoted exactly as written, so you can find
them in the file. The English meaning follows in brackets, for example
"Skonto" (cash discount).

**It says a part of the document was read with text recognition.**
That page was a scan or photo. Numbers from scans are usually right, but
check important ones, especially from blurry or skewed pages.

**The answer takes very long.**
Large scans need time, every page is read. If several people ask at the
same moment and all answer places are taken, the next question waits its
turn ("waiting" in the status line).

**The number is wrong.**
Check the "Calculated from" line, then ask again more precisely (which
column, which rows). If it's still wrong, tell the administrator the file
and the question.

**After uploading, it says a value "doesn't fit the rest of the column".**
The file has something in the wrong place, for example a serial number in
the quantity column (the note names the row). Notes like this are under
the answer, folded into "Hinweise zur Datei"; click it to open. Nothing in your file is
changed; calculations leave that value out and say so. Correct the cell in
the original file and attach it again if it should count.

**Can I upload a messy file?**
Yes. Notes between numbers ("n.v.", "-"), empty rows, several tables on one
sheet, columns without a heading: all of it is read. Anything that could
make a total wrong is pointed out when you upload.

**Can it read handwriting?**
Neat handwriting sometimes, but don't rely on it.

**Can I upload very large files?**
Up to 200 MB. Very long PDFs (hundreds of pages) work but take a while to
read the first time; follow-up questions are fast.

**Where are the files I downloaded (Excel, CSV)?**
In your browser's Downloads folder. The link in the chat keeps working,
so you can download it again later.

---

**Next (for the administrator):** [SETTINGS.md](SETTINGS.md) explains
what can be adjusted.
