const chat = document.querySelector("#chat");
const form = document.querySelector("#composer");
const promptInput = document.querySelector("#prompt");
const sendButton = document.querySelector("#send");
const repositoryInput = document.querySelector("#repository");
const repositoryStatus = document.querySelector("#repo-status");
const connectRepositoryButton = document.querySelector("#connect-repo");
const modelStatus = document.querySelector("#model-status");
fetch("/api/health").then(response => {
  if (!response.ok) throw new Error("Health check failed");
  return response.json();
}).then(health => {
  modelStatus.textContent = health.model + " (" + health.provider + ")";
}).catch(() => {
  modelStatus.textContent = "Model status unavailable";
});
function normalizeRepository(value) {
  const repository = value.trim().replace(/^https?:\/\/(?:www\.)?github\.com\//i, "").replace(/^git@github\.com:/i, "").replace(/\.git$/i, "").replace(/^\/+|\/+$/g, "");
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repository)) throw new Error("Enter a GitHub repository as owner/repository.");
  return repository;
}
function saveRepository() {
  try {
    const repository = normalizeRepository(repositoryInput.value);
    repositoryInput.value = repository;
    localStorage.setItem("git-analyzer-repository", repository);
    repositoryStatus.textContent = "Repository selected";
    return repository;
  } catch (error) {
    repositoryStatus.textContent = error.message;
    throw error;
  }
}
function escapeHtml(value) {
  return value.replace(/[&<>'"]/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[char]));
}
function renderMarkdown(text) {
  const lines = escapeHtml(text).split(/\r?\n/), html = [];
  let listType = null;
  const closeList = () => { if (listType) html.push("</" + listType + ">"); listType = null; };
  const tick = String.fromCharCode(96);
  for (const line of lines) {
    if (!line.trim()) { closeList(); continue; }
    const heading = line.match(/^###\s+(.+)$/), bullet = line.match(/^\s*[-*]\s+(.+)$/), numbered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (heading) { closeList(); html.push("<h3>" + heading[1] + "</h3>"); }
    else if (bullet || numbered) {
      const nextType = bullet ? "ul" : "ol";
      if (listType !== nextType) { closeList(); listType = nextType; html.push("<" + listType + ">"); }
      html.push("<li>" + (bullet || numbered)[1] + "</li>");
    } else {
      closeList();
      html.push("<p>" + line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(new RegExp(tick + "([^" + tick + "]+)" + tick, "g"), "<code>$1</code>") + "</p>");
    }
  }
  closeList();
  return html.join("");
}
function addMessage(kind, content) {
  const message = document.createElement("article");
  message.className = "message " + kind;
  message.innerHTML = '<div class="message-label">' + (kind === "user" ? "YOU" : "GITSCOPE AI") + '</div><div class="bubble">' + content + "</div>";
  chat.append(message);
  chat.scrollTop = chat.scrollHeight;
  return message;
}
function addLoading() {
  return addMessage("assistant", '<span class="typing"><i></i><i></i><i></i>&nbsp; Reading GitHub metadata, commits, Actions, and repository files</span>');
}
function renderGraph(container, data) {
  if (!data || !Array.isArray(data.nodes) || !data.nodes.length || typeof cytoscape !== "function") return;
  const section = document.createElement("section");
  section.className = "architecture";
  const header = document.createElement("div");
  header.className = "architecture-header";
  const heading = document.createElement("div");
  heading.innerHTML = "<h3>" + escapeHtml(data.title || "Project architecture and module workflow") + "</h3><p>Grouped by application area; tests and individual file nodes are hidden.</p>";
  const fitButton = document.createElement("button");
  fitButton.className = "graph-fit"; fitButton.type = "button"; fitButton.textContent = "Fit map";
  const downloadLink = document.createElement("a");
  downloadLink.className = "graph-download";
  downloadLink.href = "/api/architecture.png";
  downloadLink.download = "architecture.png";
  downloadLink.textContent = "Download architecture.png";
  header.append(heading, downloadLink, fitButton);
  const graph = document.createElement("div"); graph.className = "graph";
  const legend = document.createElement("div"); legend.className = "graph-legend";
  legend.innerHTML = '<span><i class="legend-project"></i> Project</span><span><i class="legend-component"></i> Component</span><span><i class="legend-tech"></i> Technology</span>';
  const detail = document.createElement("div"); detail.className = "graph-detail";
  detail.textContent = "Select a component to see what the repository evidence shows.";
  section.append(header, graph, legend, detail); container.append(section);
  const elements = {nodes:data.nodes.map(node => node.data ? node : {data:node}), edges:(data.edges || []).map(edge => edge.data ? edge : {data:edge})};
  const cy = cytoscape({
    container:graph, elements,
    style:[
      {selector:"node",style:{"background-color":"#42566d",label:"data(label)",color:"#f1f5fa","font-size":11,"font-weight":600,"text-wrap":"wrap","text-max-width":150,"text-valign":"center","text-halign":"center",width:"label",height:"label",padding:17,shape:"round-rectangle","border-width":1,"border-color":"#7890a9"}},
      {selector:'node[type="project"]',style:{"background-color":"#47c9a2",color:"#071712","font-size":14,"font-weight":800,padding:22,shape:"ellipse","border-color":"#9df3d7","border-width":2}},
      {selector:'node[type="component"]',style:{"background-color":"#325c7a","border-color":"#77b9e6"}},
      {selector:'node[type="technology"]',style:{"background-color":"#574983","border-color":"#b8a6ff"}},
      {selector:"edge",style:{width:2,"line-color":"#5d758b","target-arrow-color":"#8ca4b9","target-arrow-shape":"triangle","curve-style":"bezier",label:"data(label)",color:"#bdc9d5","font-size":9,"text-background-color":"#10161e","text-background-opacity":1,"text-background-padding":3}},
      {selector:":selected",style:{"border-color":"#8cf2d4","border-width":3,"overlay-opacity":0.08}}
    ],
    layout:{name:"breadthfirst",directed:true,roots:"#project-root",padding:35,spacingFactor:1.25,animate:false}
  });
  fitButton.addEventListener("click", () => cy.fit(undefined,35));
  cy.on("tap","node",event => {
    const node=event.target.data();
    detail.innerHTML="<strong>"+escapeHtml(node.label || "Component")+"</strong><span>"+escapeHtml(node.description || "")+"</span>";
  });
  requestAnimationFrame(() => cy.fit(undefined,35));
}
async function submitPrompt(text) {
  const prompt=text.trim(); if (!prompt) return;
  let repository;
  try { repository=saveRepository(); } catch (_) { promptInput.focus(); return; }
  document.querySelector(".intro")?.remove();
  addMessage("user","<p>"+escapeHtml(prompt)+"</p>");
  promptInput.value=""; promptInput.style.height="auto"; sendButton.disabled=true;
  repositoryStatus.textContent="Reading "+repository;
  const loading=addLoading();
  try {
    const response=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({prompt,repository})});
    const payload=await response.json();
    if (!response.ok) throw new Error(payload.detail || "Repository analysis failed.");
    loading.remove();
    const answer=addMessage("assistant",renderMarkdown(payload.text_response));
    renderGraph(answer.querySelector(".bubble"),payload.graph_data);
    repositoryStatus.textContent="Read "+repository;
  } catch (error) {
    loading.remove(); repositoryStatus.textContent="Could not read repository";
    addMessage("assistant","<p><strong>Unable to analyze this repository.</strong></p><p>"+escapeHtml(error.message || "Please retry.")+"</p>");
  } finally { sendButton.disabled=false; promptInput.focus(); }
}
form.addEventListener("submit",event=>{event.preventDefault();submitPrompt(promptInput.value);});
promptInput.addEventListener("input",()=>{promptInput.style.height="auto";promptInput.style.height=Math.min(promptInput.scrollHeight,160)+"px";});
promptInput.addEventListener("keydown",event=>{if(event.key==="Enter"&&!event.shiftKey){event.preventDefault();form.requestSubmit();}});
document.querySelectorAll("[data-prompt]").forEach(button=>button.addEventListener("click",()=>submitPrompt(button.dataset.prompt)));
connectRepositoryButton.addEventListener("click",()=>{try{saveRepository();}catch(_){repositoryInput.focus();}});
const savedRepository=localStorage.getItem("git-analyzer-repository");
if(savedRepository){repositoryInput.value=savedRepository;repositoryStatus.textContent="Repository selected";}
