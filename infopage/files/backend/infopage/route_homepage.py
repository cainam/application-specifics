from fastapi import APIRouter
from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

import subprocess
import logging
import functools
import requests
import os

import infopage.helper

logging.basicConfig(level = logging.DEBUG)
logger = logging.getLogger(__name__)


def log(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        args_repr = [repr(a) for a in args]
        kwargs_repr = [f"{k}={v!r}" for k, v in kwargs.items()]
        signature = ", ".join(args_repr + kwargs_repr)
        logger.debug(f"function {func.__name__} called with args {signature}")
        try:
            result = func(*args, **kwargs)
            return result
        except Exception as e:
            logger.exception(f"Exception raised in {func.__name__}. exception: {str(e)}")
            raise e
    return wrapper


templates = Jinja2Templates(directory="templates")
general_pages_router = APIRouter()
registry = os.environ.get("REGISTRY")
deploy_log = os.environ.get("DEPLOY_LOG")
	
loglev = logging.getLogger("uvicorn.access").level

block_endpoints = ["/check"]
class LogFilter(logging.Filter):
    def filter(self, record):
        if record.args and len(record.args) >= 3:
            #if (record.args[2] in block_endpoints
            #    and record.args[4] == "200"):
            if record.args[2] in block_endpoints:
                return False
        return True

uvicorn_logger = logging.getLogger("uvicorn.access")
uvicorn_logger.addFilter(LogFilter())

@general_pages_router.get("/")
async def home(request: Request):
	return templates.TemplateResponse(request=request,name="homepage.html",context={})

@general_pages_router.get("/check")
async def check(request: Request):
    return "ok"

#logging.getLogger("uvicorn.access").setLevel(logging.DEBUG)

@general_pages_router.get("/node_status")
async def node_status(request: Request):
    content = infopage.helper.node_info()
    return templates.TemplateResponse(request=request,name="node_info.html",context={"nodes": content, "name": "node status"})

@general_pages_router.get("/virtual_services")
async def vs(request: Request):
    content = infopage.helper.vs_info()
    return templates.TemplateResponse(request=request,name="vs_info.html",context={"vss": content, "name": "virtual services"})

@general_pages_router.get("/test_results")
async def test_results(request: Request):
    last_start, tests = infopage.helper.test_results()
    return templates.TemplateResponse(request=request,name="test_results.html",context={"tests": tests, "name": "test results"})

@general_pages_router.get("/services_status")
def services_status(request: Request):
    import re
    from datetime import datetime

    output={}
    if registry:
      output["registry"] = subprocess.run(["curl","-k","-s","-X","GET","-I","https://"+registry+"/v2/_catalog"], capture_output=True).stdout.decode('ascii')
    else:
      output["registry"] = 'REGISTRY environment variable not set or empty'

    stage3_html = subprocess.run(["curl","-s","http://distfiles.gentoo.org/releases/arm64/autobuilds/current-stage3-arm64-musl-hardened-openrc/"], capture_output=True, text=True, encoding='utf-8').stdout
    stage3_pattern = re.compile(r'<a\s+href=["\'](.*?\.tar\.xz)["\'][^>]*>', re.IGNORECASE)
    stage3_match = stage3_pattern.search(stage3_html)
    output['stage3'] = stage3_match.group(1) if stage3_match else ''
    logger.info("stage3:"+str(output['stage3']))

    url = 'https://distfiles.gentoo.org/snapshots/'
    try:
        response = requests.get(url)
        response.raise_for_status()  # Raise an HTTPError for bad responses (4xx or 5xx)
        portage_html = response.text
    except requests.exceptions.RequestException as e:
        print(f"Error fetching URL: {e}")
        portage_html = ''

    portage_pattern = re.compile(r'<a[^>]*href=["\'](portage-(\d{8})\.tar\.xz)["\'][^>]*>', re.IGNORECASE)
    latest_file_name = ''
    latest_date = None

    for match in portage_pattern.finditer(portage_html):
        full_file_name = match.group(1) # e.g., "portage-20250713.tar.xz"
        date_string = match.group(2)    # e.g., "20250713"
        try:
            current_date = datetime.strptime(date_string, '%Y%m%d')
        except ValueError:
            # Skip if the date string doesn't match the expected format
            continue

        if latest_date is None or current_date > latest_date:
            latest_date = current_date
            latest_file_name = full_file_name
    output['stage3'] = output['stage3'] + '\n' + latest_file_name

    if deploy_log:
      try:
        with open("example.txt", "r", encoding="utf-8") as f:
          output['deploy'] = f.read()
      except FileNotFoundError:
        output['deploy'] = "deploy file "+deploy_log+" not found"
    else:
      output['deploy'] = "DEPLOY_LOG variable not set"

    # logger.info("response: "+response)
    return templates.TemplateResponse(request=request,name="service_status.html",context={"content": output, "name": "service status" } )

@general_pages_router.post("/delete_image")
async def delete_image(request: Request):
    import hashlib

    cacert = '/certs/service-ca-bundle.crt'
    payload = await request.json()
    logger.info("/delete_image called, body: "+str(payload ) )

    # header includes digest already, but I went to compute it from the body
    headers = {'Accept': 'application/vnd.docker.distribution.manifest.v2+json,application/vnd.oci.image.manifest.v1+json'}
    manifest = requests.get("https://"+registry+"/v2/"+payload["image"]+"/manifests/"+payload["tag"], verify=cacert, headers=headers)
    hexdigest = hashlib.sha256(manifest.text.encode()).hexdigest()
    logger.info("digest for deletion: "+hexdigest)
    
    del_return = requests.delete("https://"+registry+"/v2/"+payload["image"]+"/manifests/sha256:"+hexdigest, verify=cacert, headers=headers)
    #logger("del_return: "+str(del_return))

    logger.info("status:"+str(del_return.status_code))
    return ""

@general_pages_router.get("/registry_images")
def registry_images(request: Request):
  cacert = '/certs/service-ca-bundle.crt'
  headers = {}
  if not registry:
    return "REGISTRY environment variable not set"

  images = requests.get("https://"+registry+"/v2/_catalog", verify=cacert, headers=headers).json()

  images_list = []
  for i in images["repositories"]:
    versions = requests.get("https://"+registry+"/v2/"+i+"/tags/list", verify=cacert, headers=headers).json()
    if versions["tags"] is None:
      images_list.append([i, 'None'])
    else:
      for t in versions["tags"]:
        images_list.append([i, t])

  return templates.TemplateResponse(request=request,name="images_list.html",context={"images_list": images_list, "name": "registry images" } )

@general_pages_router.get("/software")
def software(request: Request, software: str | None = None):
    # if software is None, table is rendered, if software is set, then the row of one software is rendered
    raw, content = infopage.helper.software(software)
    if (software is None ):
      return templates.TemplateResponse(request=request,name="software.html",context={"content": content, "raw": raw, "name": "software"})
    else:
      logger.info("software: "+software+" content:"+str(content))
      return templates.TemplateResponse(request=request,name="software_versions.html",context={"content": content, "raw": raw})

@general_pages_router.get("/flow_list")
def flow_list(request: Request):
  token = infopage.helper.generate_jwt()
  headers = {"Authorization": f"Bearer {token}"}
  flows = requests.get("http://colombo.tools/flows", headers=headers).json()
  sorted_flows = sorted(flows, key=lambda x: x["ts"], reverse=True)
  for flow in sorted_flows:
    logger.info("flow: "+str(flow))
  return templates.TemplateResponse(request=request,name="flow_list.html",context={"flows": sorted_flows, "name": "List of Flows"})

@general_pages_router.post("/get_flow")
async def get_flow(request: Request):
  payload = await request.json()
  logger.info("/get_flow called, payload: "+str(payload ) )
  flow_id = payload.get("flow")
  if not flow_id:
    return {"error": "Missing 'flow' key in payload"}, 400

  token = infopage.helper.generate_jwt()
  headers = {"Authorization": f"Bearer {token}"}
  return requests.get("http://colombo.tools/flows/" + str(flow_id), headers=headers).json()

@general_pages_router.get("/etcd")
async def etcd(request: Request):
    try:
        # Get etcd status data for homepage display
        etcd_data = infopage.helper.get_etcd_data()
        return templates.TemplateResponse(
            request=request,
            name="etcd.html",
            context={"etcd_data": etcd_data, "name": "Etcd Cluster Status"}
        )
    except Exception as e:
        logger.error(f"Error fetching etcd data: {e}")
        return templates.TemplateResponse(
            request=request,
            name="etcd.html",
            context={"error": f"Failed to fetch etcd data: {str(e)}", "name": "Error"}
        )
