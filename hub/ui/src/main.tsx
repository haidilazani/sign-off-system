import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./app.css";
import { start } from "./hub";

start();
createRoot(document.getElementById("app")!).render(<StrictMode><App /></StrictMode>);
