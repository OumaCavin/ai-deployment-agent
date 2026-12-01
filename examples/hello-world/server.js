const express = require("express");

const app = express();
const port = process.env.PORT || 3000;

app.get("/", (request, response) => {
  response.send("Hello from the zero-touch deployment agent");
});

app.listen(port, "0.0.0.0", () => {
  console.log("listening on port " + port);
});
