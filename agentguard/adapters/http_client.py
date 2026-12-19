"""Tool-only client for the loopback demo service; not a managed Runtime adapter."""
import json
from dataclasses import asdict
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError
from urllib.parse import urlsplit

from agentguard.contracts import GuardError, Intent, ident
from agentguard.adapters import CapabilityProfile


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LocalGatewayClient:
    profile = CapabilityProfile("local-tool-api", frozenset({"mandatory_dispatch", "result_release"}))

    def __init__(self, endpoint, token, timeout=5):
        parsed=urlsplit(endpoint)
        if (parsed.scheme!="http" or parsed.hostname!="127.0.0.1"
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"","/"}):
            raise ValueError("reference client requires explicit loopback service")
        self.endpoint,self.token,self.timeout=endpoint.rstrip("/"),token,timeout
        self._opener=build_opener(ProxyHandler({}),_NoRedirect())

    def _request(self,method,path,body=None):
        payload=None if body is None else json.dumps(body).encode()
        req=Request(self.endpoint+path,data=payload,method=method,
                    headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        try:
            with self._opener.open(req,timeout=self.timeout) as r:
                return json.load(r)
        except HTTPError as exc:
            raise GuardError("HTTP_"+str(exc.code)) from None

    def admit(self,grant_id):
        return self._request("POST","/v1/sessions/admit",{"grant_id":grant_id})["session_id"]

    def submit(self,intent:Intent):
        return self._request("POST","/v1/requests",asdict(intent))

    def execute(self,rid):
        return self._request("POST",f"/v1/requests/{ident(rid)}/execute")

    def get(self,rid):
        return self._request("GET",f"/v1/requests/{ident(rid)}")

    def preview(self,rid):
        return self._request("GET",f"/v1/requests/{ident(rid)}/preview")

    def review(self,rid,plan_digest,approve):
        return self._request("POST",f"/v1/requests/{ident(rid)}/review",
                             {"plan_digest":plan_digest,"approve":approve})
