# Help us test the code search: write 5 questions

**Time needed:** about 15 minutes. **Skill needed:** you know our code and the questions people ask about it.

## What this is

We are building a search tool that answers questions about our code ("where do we ...?",
"how does ... work?"). To know whether it works, we need real questions from real people, with
the place in the code where the answer lives. Your questions become the test.

## What to do

1. Open `question_template.csv` in Excel (or any editor). Delete the two EXAMPLE rows.
2. Add **5 rows** (more is welcome). One row per question. Fill in the columns:

| Column | What to put | Required |
|--------|-------------|----------|
| `contributor` | Your name. | yes |
| `repo` | The repo the answer is in (e.g. `mes-repo`, `qms`). **Leave blank if you are not sure.** | no |
| `question` | The question, in your own words, as you would ask a teammate. | yes |
| `answer` | Where the answer is in the code: a file name, a class, or `Class.Method`. Several acceptable answers: separate with a semicolon `;`. Partial names are fine. | yes |
| `notes` | Anything that helps us (why it is tricky, a better name for it). | no |

3. Save as CSV and send it back (or drop it in the shared folder).

## Writing good questions

**Do** ask what you would really ask:
- "How do we handle a failed login to the external system?"
- "Where is the shift handoff recorded?"
- "What stops two people from releasing the same work order?"

**Don't**
- Put the answer's name in the question. "Where is `GetActiveJobsAsync` used?" tests nothing.
  Describe what it *does* instead: "How do we find the jobs still in progress?"
- Ask something with no single place for an answer ("How does the whole system work?").
- Copy a question from the code or comments. Use the words you would use out loud.

**A mix is ideal:** a couple of "how does X work", a couple of "where is X", and one that is
hard or vague. Hard ones are the most useful to us.

## What the answer column accepts

| You write | We understand |
|-----------|---------------|
| `OrderService.Create` | that method |
| `OrderService` | that class |
| `OrderService.cs` | that file |
| `Services/OrderService.cs` | that file, exact folder |
| `A.cs; B.Method` | either one counts as correct |

If you only remember part of a name, write what you know. We check it against the code and
come back to you if it is ambiguous. If you do not know the file at all, describe it in
`notes` and leave `answer` empty; we will help fill it in.

## What happens next

The questions are loaded into the test set. Some are set aside (chosen automatically) and never
used for tuning, so the results stay honest. Your name is kept with each question so we can ask
you if something is unclear.
