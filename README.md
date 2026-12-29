# Ask Your Database

Ask a SQLite database questions in plain English. It can read your data but never change it.

Runs on your own computer with a free local model. No API key, no paid service.

## Set up

Install [Ollama](https://ollama.com) and Python 3.11 or newer, then:

```
ollama create local-ai -f Modelfile
pip install -r requirements.txt
```

If your computer is slow, set the environment variable `OLLAMA_TIMEOUT` to the number of seconds to wait
for a reply. Without it, that is 300.

## Use it

```
python askdb.py --demo
python askdb.py demo.db --tables
python askdb.py demo.db --sample orders
python askdb.py sales.csv "Total amount by city"      # a .csv or .tsv file works too
python askdb.py demo.db --sql "SELECT * FROM customers"
python askdb.py demo.db "Total sales by city"
python askdb.py demo.db "Total sales by city" --chart        # bars for a name and a number
python askdb.py demo.db "Total sales by city" --save result.csv      # or result.json
```

Or use the web page. Run this, then open http://localhost:8000:

```
python web.py demo.db
```

![The web page with a question, a table of results and the SQL query](docs/web-page.png)

Open "What can I ask about?" on the page to see the tables and their columns.
The page works only on your own computer. In this picture the query was written by hand, not by the model.

## How it works

1. The model sees the table definitions, not your data, and writes a query.
2. The file is opened read-only, and SQLite itself refuses anything except reading.
3. If the query fails, the error goes back to the model so it can correct it.
4. The query is always shown, so you can check it. Slow queries stop after 5 seconds.

## Limits

- A query can run without errors and still answer the wrong question. Read the SQL.
- SQLite only.
- The automated tests (`pytest`) use a stand-in for the model. Answer quality with a real model
  has not been measured.
