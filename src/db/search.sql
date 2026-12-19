-- Top-k chunks by cosine distance (smaller = more similar).
-- ORDER BY uses the bare <=> expression, ascending, with LIMIT, so an HNSW
-- index (vector_cosine_ops) can serve it once one is added.
SELECT d.title,
       d.s3_key,
       c.chunk_index,
       c.embedding <=> %(query)s AS distance,
       c.content
FROM chunks c
JOIN documents d ON d.id = c.document_id
ORDER BY c.embedding <=> %(query)s
LIMIT %(k)s;
