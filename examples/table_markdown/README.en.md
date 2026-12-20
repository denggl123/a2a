<!-- source: be0274715e65 -->
# Turn spreadsheet rows into Markdown

[Chinese](https://github.com/denggl123/a2a/blob/dev/examples/table_markdown/README.md) · [Try in Colab](https://colab.research.google.com/github/denggl123/a2a/blob/dev/examples/first_trade.ipynb) · [First trade](../../docs/PILOT.en.md)

Copying spreadsheet rows usually produces tab-separated values (TSV). This service turns TSV or comma-separated values (CSV) into a table you can paste into GitHub. It works on text without opening files, fetching URLs or calling a model. Start with the fictional rows below.

## Try a trade

Run steps 1 and 4 in the notebook. With the project dependencies installed, you can also run this from the repository root.

```sh
python examples/table_markdown/trial.py
```

A neighbour introduces the provider. The buyer verifies a signed delivery and retries the same order. The tool gets one request. The three temporary peers produce one public sample and skip all settlement. Expect the following table in `result.markdown` and `true` in `expected_matched`. The peers are removed on exit.

| SKU | Product | Units |
| --- | --- | --- |
| 001 | Pen | 10 |
| 002 | Folder | 25 |

To try other public data, run `python examples/table_markdown/trial.py --stdin` and send one UTF-8 JSON object followed by end of input. The output appears in your terminal. Without an independent reference answer, `expected_matched` is `null`.

```json
{"format":"tsv","text":"SKU\tProduct\tUnits\n001\tPen\t10\n002\tFolder\t25\n"}
```

## Connect to your node

Start the server in one terminal and the check in another. Omit `--execute` for an offline configuration check that sends no requests. The Windows kit provides `A2N.exe` as a substitute for `a2n-sdk`.

```sh
python examples/table_markdown/agent.py --port 9021
a2n-sdk check-provider --case examples/table_markdown/check.json --endpoint http://127.0.0.1:9021/invoke --execute
```

Choose JSON HTTP, endpoint `http://127.0.0.1:9021/invoke`, skill `table-markdown` and the description in [card.json](card.json). Neither running nor checking the tool lists it on a live node. Before listing, make sure both parties understand that each offer's first ten successful technical deliveries are free and always become redacted public samples. Use only inputs and outputs suitable for publication.

- UTF-8 text up to 16 KiB. Provide 2 to 16 distinct, nonempty headers, compared after stripping whitespace and ignoring case. Include 1 to 200 data rows, up to 512 characters per cell.
- The tool skips blank lines, keeps numeric text, trims outer spaces and tabs, escapes pipes and HTML, and renders embedded line breaks as `<br>`. For a ragged row the error contains a line number and code only.
- The server listens on loopback. Stop it with Ctrl+C after testing. Keep it running if you host the service.

## Check two tools against the same examples

Run `python examples/table_markdown/compare.py --execute` to check four fixed inputs. The separate comparison uses the [MarkItDown MCP](https://pypi.org/project/markitdown-mcp/) conversion tool. An [upstream request for TSV support](https://github.com/microsoft/markitdown/issues/2022) motivated one case. The results describe these exact inputs and formatting requirements only. They imply no upstream endorsement.

| Input | Table tool | MarkItDown MCP |
| --- | --- | --- |
| Chinese text and two decimal places | Match | Match |
| Literal pipe and quoted comma | Match | Match |
| Leading blank line | Match | Match |
| TSV with leading zeroes | Match | Delivered, different format |

The isolated run on 2026-12-20 used MarkItDown 0.1.10, markitdown-mcp 0.0.1a9 and MCP 2.3.0 with text dependencies only. The reference tool receives embedded text data URIs. The check compares the Markdown string including whitespace and punctuation. Each case uses a fresh network. Replaying a request gives one execution in total. A delivered result with a different format still produces one public sample. The check reports `output_mismatch` separately. No settlement occurs.

Building needs internet access. Run offline as an unprivileged user with a read-only filesystem. Keep files, credentials and the Docker socket out of the container. Run only the fixed examples below and use the observed results.

```sh
docker build -t a2n-table-base -f docker/Dockerfile .
docker build -t a2n-table-lab -f examples/table_markdown/Dockerfile .
docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=192m --cap-drop ALL --security-opt no-new-privileges --pids-limit 160 --memory 1g --cpus=1.5 --user 65534:65534 -e HOME=/tmp -e PYTHONUTF8=1 -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 a2n-table-lab
```
