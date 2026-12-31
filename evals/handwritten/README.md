# Write an eval by hand

You don't need to code. An eval is one text file: what a user asks, and what is true of a good reply.
This folder is only for evals that people write. The ones Claude drafted are in `apsim_evals/cases/`.

1. **Copy** `_template.toml` and give the copy its own name, such as `late_frost.toml`.
2. **Fill it in** with any text editor. The notes in the file say what goes where.
3. **Check** it, from the `evals` folder. You need the setup in [Run them](../README.md#run-them). The first
   command prints what the model will be asked, or what to fix. The second adds a row for it to `review.csv`:

   ```
   uv run python -m apsim_evals.handwritten
   uv run python -m apsim_evals.review sync
   ```

4. **Run** it, with the name from its `id` line:

   ```
   uv run inspect eval apsim_evals/tasks.py@agent --model claude-code/claude-haiku-5-5 --sample-id late_frost
   ```

What makes a good one:

- You have seen a model, or a person, get it wrong.
- The question doesn't hint at the mistake.
- Each statement tests one thing that matters to the user. Leave out statements about style.
- Two experts would give the same yes or no to every statement.

**Numbers.** A number typed in under `[expect]` is only right on the engine you got it from (`standin`, the
toy crop model used by default, or `apsim`, the real one). To have an eval that works on both, leave `[expect]` out and write statements.

**Sample replies.** One good and one bad reply test the judge. They're worth writing, but you can leave
them out.
