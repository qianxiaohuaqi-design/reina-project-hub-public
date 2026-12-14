"""Bounded non-destructive graph operations shared by member MCP."""
from copy import deepcopy
from fastapi import HTTPException


def patch_graph(content, operations):
    def reject(message):
        raise HTTPException(422,message)
    if not isinstance(operations,list) or not 1<=len(operations)<=100:
        reject("Expected 1–100 diagram operations")
    graph=deepcopy(content)
    nodes={n["id"]:n for n in graph["nodes"]}
    if any(not isinstance(e.get("id"),str) or not e["id"] for e in graph["edges"]):
        reject("Legacy edges without IDs must be repaired in the editor before patching")
    edges={e["id"]:e for e in graph["edges"]}
    if len(edges)!=len(graph["edges"]):reject("Duplicate legacy edge IDs")
    for op in operations:
        if not isinstance(op,dict) or set(op)-{"action","id","value"}:
            reject("Invalid diagram operation")
        action,identifier=op.get("action"),op.get("id")
        if not isinstance(identifier,str) or not 1<=len(identifier)<=100:
            reject("Invalid diagram identifier")
        value=op.get("value")
        if action=="add_node":
            if identifier in nodes or not isinstance(value,dict) or set(value)-{"position","data"} or not isinstance(value.get("position"),dict) or not isinstance(value.get("data"),dict):
                reject("Invalid or duplicate diagram node")
            nodes[identifier]={"id":identifier,"type":"studio",**value}
        elif action=="update_node":
            if identifier not in nodes or not isinstance(value,dict) or set(value)-{"position","data"}:
                reject("Invalid diagram node update")
            node=nodes[identifier]
            if "position" in value:
                if not isinstance(value["position"],dict):reject("Invalid position")
                node["position"]=value["position"]
            if "data" in value:
                if not isinstance(value["data"],dict):reject("Invalid node data")
                existing=node.get("data")
                node["data"]={**(existing if isinstance(existing,dict) else {}),**value["data"]}
        elif action=="delete_node":
            if identifier not in nodes or value is not None:reject("Unknown diagram node")
            del nodes[identifier]
            edges={k:e for k,e in edges.items() if identifier not in (e["source"],e["target"])}
        elif action=="add_edge":
            if identifier in edges or not isinstance(value,dict) or set(value)-{"source","target","label","type","data"}:
                reject("Invalid or duplicate diagram edge")
            if not all(isinstance(value.get(k),str) and value[k] in nodes for k in ("source","target")) or value["source"]==value["target"]:
                reject("Invalid edge endpoints")
            edges[identifier]={"id":identifier,**value}
        elif action=="update_edge":
            if identifier not in edges or not isinstance(value,dict) or set(value)-{"label","type","data"}:
                reject("Invalid diagram edge update")
            edges[identifier].update(value)
        elif action=="delete_edge":
            if identifier not in edges or value is not None:reject("Unknown diagram edge")
            del edges[identifier]
        else:
            reject("Unsupported diagram operation")
    graph["nodes"],graph["edges"]=list(nodes.values()),list(edges.values())
    from app.studio import validate_content
    validate_content("mind",graph)
    return graph
