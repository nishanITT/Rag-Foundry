# Frontend graph schema upload

The ingestion API accepts a graph schema as JSON text in the multipart `graph_schema` field on `POST /collections/{collection_id}/ingestion-jobs`. The backend parses and validates the schema before registering the document. The frontend can therefore use a JSON file picker without changing the API.

```javascript
async function submitIngestion({ collectionId, documentFile, graphSchemaFile, authorization }) {
  const form = new FormData();
  form.append("file", documentFile);

  if (graphSchemaFile) {
    const graphSchema = JSON.parse(await graphSchemaFile.text());
    form.append("graph_schema", JSON.stringify(graphSchema));
  }

  const response = await fetch(
    `/collections/${encodeURIComponent(collectionId)}/ingestion-jobs`,
    {
      method: "POST",
      headers: { Authorization: authorization },
      body: form,
    },
  );

  if (!response.ok) {
    throw new Error(`Ingestion submission failed (${response.status})`);
  }
  return response.json();
}
```

Do not set the multipart `Content-Type` header manually; the browser supplies the boundary. A malformed JSON file or invalid graph schema returns `422`. If the user does not select a schema file, omit `graph_schema`; the backend can generate a Graphiti proposal and pause for review. The graph schema contract and example are in [`graph-schema.example.json`](../config/graph-schema.example.json).

This repository contains the backend API only; the file picker and upload form still need to be added to the host frontend.
