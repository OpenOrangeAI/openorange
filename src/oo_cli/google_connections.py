"""Google connections: browser consent and explicitly granted Workspace actions. No OAuth token passes through oo; the one secret it sends is an administrator's own Google app's, from its file."""
from __future__ import annotations
import base64
import binascii
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote
from . import auth, confirm, transport
from .display import dumps
from .errors import CliError

MAX_BODY_BYTES = 6 * 1024 * 1024
MAX_RESPONSE_BYTES = 14 * 1024 * 1024
MAX_CLIENT_FILE_BYTES = 64 * 1024
MAX_PICKER_KEY = 500

def add_parsers(groups, connection):
    group = groups.add_parser(
        'connections', parents=[connection], help='connect Google with a browser link and manage your grants',
        epilog=('examples:\n'
                '  oo connections google --capability calendar.read\n'
                '  oo connections google --agent nova --capability drive.file\n'
                '  oo connections google --client own --capability gmail.read\n'
                '  oo connections google client set --file client.json\n'
                '  oo connections list\n'
                '  oo connections gmail-search CONNECTION_ID is:unread'))
    commands = group.add_subparsers(dest='connection_command')
    commands.add_parser('list', parents=[connection], help='your Google accounts and explicit agent grants')
    connect = commands.add_parser('google', parents=[connection], help='print a click-to-connect link for a person; no pasted code',
                                  epilog=('examples:\n'
                                          '  oo connections google --capability calendar.read\n'
                                          '  oo connections google --client own --capability gmail.read\n'
                                          '  oo connections google client show'))
    connect.add_argument('--agent', help='grant this named agent the requested service access; an agent always requests for itself')
    connect.add_argument('--capability', action='append', help='a capability oo connections catalog marks available; required, repeat for several')
    connect.add_argument('--client', choices=('openorange', 'own'), metavar='CLIENT',
                         help="whose Google app the person approves: openorange (the default) or own, your organization's, once an administrator set it")
    own = connect.add_subparsers(dest='google_command')
    # Without a command, oo connections google asks for a connection, as oo skill prints the skill.
    connect.set_defaults(command_dest='group')
    client = own.add_parser('client', parents=[connection], help="your organization's own Google app (Sunport administrators)",
                            description=("Your organization's own Google OAuth client. Connections made with it get whatever it "
                                         "requests and Google grants; Google's rules for your app apply. Create it in "
                                         "Google Cloud with 'Use this client for an AI-powered agent' selected."),
                            epilog=('examples:\n'
                                    '  oo connections google client show\n'
                                    '  oo connections google client set --file client.json --picker-key-file picker-key.txt\n'
                                    '  oo connections google client clear --yes'))
    actions = client.add_subparsers(dest='client_command')
    actions.add_parser('show', parents=[connection],
                       help='the app set, and the redirect URI and JavaScript origin to register for it in Google Cloud')
    setting = actions.add_parser('set', parents=[connection], help='set it from the OAuth client JSON file Google Cloud downloads')
    setting.add_argument('--file', required=True, help='the downloaded client JSON file ({"web": ...} or {"installed": ...})')
    setting.add_argument('--picker-key-file', metavar='FILE',
                         help='a file holding the Google Picker API key, for Drive files you choose; - reads standard input')
    clear = actions.add_parser('clear', parents=[connection], help='remove it; every connection made with it ends')
    confirm.risky(clear, "Remove your organization's Google app? Every connection made with it ends.")
    catalog = commands.add_parser('catalog', parents=[connection], help='discover Workspace capabilities, operations and parameter schemas')
    catalog.add_argument('--service', help='show one service, for example gmail, calendar or sheets')
    catalog.add_argument('--operation', help='show one operation with its complete parameter schema')
    operation = commands.add_parser('do', parents=[connection], help='perform a catalogued Workspace action using an explicitly selected connection')
    operation.add_argument('connection_id', help='the connection ID from oo connections list')
    operation.add_argument('operation', help='the exact operation ID from oo connections catalog')
    parameters = operation.add_mutually_exclusive_group()
    parameters.add_argument('--params', default='{}', help='operation parameters as a JSON object')
    parameters.add_argument('--params-file', help='read operation parameters from a UTF-8 JSON file (up to 6 MiB)')
    operation.add_argument('--param', action='append', default=[], help='one NAME=VALUE parameter; repeat for several; values may be JSON')
    operation.add_argument('--save', metavar='PATH', help='a read only: write the file it returns (a Drive download or export, a Gmail '
                           'attachment) to PATH, a new file readable by you alone, instead of printing its content')
    operation.add_argument('--standing-days', type=int, metavar='DAYS',
                           help='an ordinary event created, changed or deleted without guests on the main calendar, sending '
                           'no updates: ask its owner to let you make such changes for DAYS (1-31) without asking for each')
    confirm.risky(operation, None)  # The authoritative catalog determines risk after authentication.
    status = commands.add_parser('status', parents=[connection], help='follow a connection request')
    status.add_argument('request_id', help='the request ID returned by oo connections google')
    disconnect = commands.add_parser('disconnect', parents=[connection], help='end one explicit Google grant')
    disconnect.add_argument('connection_id', help='the connection ID from oo connections list')
    confirm.risky(disconnect, 'Disconnect Google connection {connection_id}? Its agent loses access.')
    search = commands.add_parser('gmail-search', parents=[connection], help='search an explicitly selected Gmail connection (read only)')
    search.add_argument('connection_id', help='the connection ID from oo connections list')
    search.add_argument('query', help='the Gmail search query, for example from:sender@example.com')
    search.add_argument('--limit', type=int, default=10, help='maximum messages to return, from 1 to 20 (default: 10)')
    search.add_argument('--page-token', help='the next-page token returned by an earlier search')
    read = commands.add_parser('gmail-read', parents=[connection], help='read one message in an explicitly selected connection')
    read.add_argument('connection_id', help='the connection ID from oo connections list')
    read.add_argument('message_id', help='the message ID returned by oo connections gmail-search')

def _client_file(path):
    """client_id and client_secret from the OAuth client JSON Google Cloud downloads."""
    try:
        with Path(path).open('rb') as source:raw=source.read(MAX_CLIENT_FILE_BYTES+1)
        data=json.loads(raw) if len(raw)<=MAX_CLIENT_FILE_BYTES else None
        app=next((data[kind] for kind in ('web','installed') if isinstance(data,dict) and isinstance(data.get(kind),dict)),{})
        client={'client_id':app.get('client_id'),'client_secret':app.get('client_secret')}
    except (OSError,ValueError):client={}
    if not all(isinstance(client.get(key),str) and client[key].strip() for key in ('client_id','client_secret')):
        raise CliError('invalid_input','Give the OAuth client JSON file Google Cloud downloads, with its client_id and client_secret.')
    return client

def _picker_key(path):
    """The Picker API key from a file, or standard input for -: never an argument."""
    try:
        if path=='-':raw=sys.stdin.read(MAX_PICKER_KEY+3)
        else:
            with Path(path).open(encoding='utf-8') as source:raw=source.read(MAX_PICKER_KEY+3)
    except (OSError,ValueError):raw=''
    key=raw.strip()
    if not key or len(key)>MAX_PICKER_KEY:
        raise CliError('invalid_input',f'Give the Picker API key alone, up to {MAX_PICKER_KEY} characters, in --picker-key-file FILE or on standard input (-).')
    return key

def _client(args, credential):
    """Your organization's Google app: show, set or clear it. The secret and key go to the Sunport alone."""
    path='/api/v1/connections/google/client'
    if args.client_command=='set':
        body=_client_file(args.file)
        if args.picker_key_file:body['picker_api_key']=_picker_key(args.picker_key_file)
        secrets=tuple(body[key] for key in ('client_secret','picker_api_key') if key in body)
        result=auth.request(credential.origin,'PUT',path,token=credential.token,body=body,sensitive=secrets)
        if any(transport.contains_secret(json.dumps(result).encode(),secret) for secret in secrets):
            raise CliError('api_secret_output_rejected','The Sunport answered with the secret it was sent; it is not shown.')
    else:result=auth.request(credential.origin,'DELETE' if args.client_command=='clear' else 'GET',path,token=credential.token)
    print(dumps(result,indent=2))
    return 0

def run(args, credential):
    path='/api/v1/connections/google'; method='GET'; body=None
    command=args.connection_command
    if command=='google' and args.google_command=='client':return _client(args,credential)
    if command=='google':
        if not args.capability:raise CliError('invalid_arguments','Name each permission with --capability; repeat it for several.')
        method='POST';path+='/requests';body={'capabilities':args.capability}
        if args.agent:body['agent_id']=args.agent
        if args.client:body['client']=args.client
    elif command=='catalog':path+='/catalog'
    elif command=='do':
        if args.save and Path(args.save).exists():raise CliError('invalid_input',f'{args.save} already exists; name a new file.')
        catalog=auth.request(credential.origin,'GET',path+'/catalog',token=credential.token,max_response_bytes=MAX_RESPONSE_BYTES)
        operation=next((item for item in catalog.get('operations',[]) if item['id']==args.operation),None)
        if operation is None:raise CliError('invalid_input','Unknown Google Workspace operation. Run oo connections catalog first.')
        # Only a read returns a file: an action that changes something would run, then fail to save, hiding what it made.
        if args.save and operation.get('read_only') is not True:
            raise CliError('invalid_input','--save takes a read that returns a file (a Drive download or export, a Gmail attachment); this action changes something, so run it without --save.')
        try:
            raw=args.params
            if args.params_file:
                with Path(args.params_file).open('rb') as source:raw=source.read(MAX_BODY_BYTES+1)
                if len(raw)>MAX_BODY_BYTES:raise ValueError()
            parameters=json.loads(raw)
            if not isinstance(parameters,dict):raise ValueError()
            for item in args.param:
                name,separator,value=item.partition('=')
                if not name or not separator or name in parameters:raise ValueError()
                try:parameters[name]=json.loads(value)
                except json.JSONDecodeError:parameters[name]=value
        except (ValueError,TypeError,OSError):raise CliError('invalid_input','Use a JSON object for --params or --params-file (up to 6 MiB), and unique NAME=VALUE entries for --param.') from None
        def present(value,parts):
            if not parts:return True
            key,*rest=parts
            if key=='*':return isinstance(value,list) and any(present(item,rest) for item in value)
            return isinstance(value,dict) and key in value and present(value[key],rest)
        confirmed=bool(operation.get('destructive') or operation.get('external_effect')
                       or any(present(parameters,path.split('.')) for path in operation.get('confirmation_paths',[])))
        if confirmed:
            args.risky_change=lambda _args: f"Perform {operation['label']} using Google connection {args.connection_id}? Confirm the target and recipients first."
            confirm.ask(args)
        method='POST';path+='/'+quote(args.connection_id,safe='')+'/operations/'+quote(args.operation,safe='')
        body={'parameters':parameters}
        if confirmed:body['confirmed']=True
        if args.standing_days is not None:body['standing_days']=args.standing_days
    elif command=='status': path+='/requests/'+quote(args.request_id,safe='')
    elif command=='disconnect':
        # That path clears your organization's Google app: no connection is called client.
        if args.connection_id=='client':raise CliError('invalid_input','No connection is called client. oo connections google client clear clears your organization\'s Google app.')
        method='DELETE';path+='/'+quote(args.connection_id,safe='')
    elif command=='gmail-search':
        method='POST';path+='/'+quote(args.connection_id,safe='')+'/messages/search'
        body={'q':args.query,'max_results':args.limit}
        if args.page_token:body['page_token']=args.page_token
    elif command=='gmail-read':path+='/'+quote(args.connection_id,safe='')+'/messages/'+quote(args.message_id,safe='')
    try:
        result=auth.request(credential.origin,method,path,token=credential.token,body=body,
                            held_seconds=50 if command=='do' else 0,
                            max_response_bytes=MAX_RESPONSE_BYTES,max_body_bytes=MAX_BODY_BYTES)
    except (transport.RequestFailure,CliError) as exc:
        code=exc.code if isinstance(exc,transport.RequestFailure) else exc.result['error']['code']
        status=exc.details.get('status',0) if isinstance(exc,transport.RequestFailure) else 0
        if command=='do' and (code in {'api_connection_failed','api_request_timeout','api_response_too_large','invalid_response'} or status>=500):
            raise CliError('google_operation_outcome_unknown','The action may have completed. Check its result in Google before retrying; it was not sent again.') from None
        raise
    if command=='catalog':
        own_client=result.get('own_client')
        capabilities=[item for item in result.get('capabilities',[]) if not args.service or item.get('service')==args.service]
        operations=[item for item in result.get('operations',[]) if (not args.service or item.get('service')==args.service) and (not args.operation or item.get('id')==args.operation)]
        if args.operation:
            if not operations:raise CliError('invalid_input','Unknown Workspace operation. Browse a service catalog first.')
            definitions={}
            def collect(value):
                if isinstance(value,list):
                    for item in value:collect(item)
                if not isinstance(value,dict):return
                for name,item in value.items():
                    if name=='$ref' and isinstance(item,str) and item.startswith('#/$defs/'):
                        key=item[8:]
                        if key not in definitions and key in result.get('$defs',{}):
                            definitions[key]=result['$defs'][key];collect(definitions[key])
                    else:collect(item)
            for operation in operations:collect(operation.get('input_schema',{}))
            result={'version':result.get('version'),'capabilities':capabilities,'operations':operations,'$defs':definitions}
        elif args.service:
            result={'version':result.get('version'),'capabilities':capabilities,'operations':[{key:value for key,value in item.items() if key!='input_schema'} for item in operations]}
        else:
            result={'version':result.get('version'),'capabilities':capabilities,
                    'services':[{'service':service,'operations':sum(item.get('service')==service for item in operations)} for service in sorted({item['service'] for item in capabilities})]}
        # Your organization's own Google app, when an administrator set one (oo connections google --client own).
        if own_client is not None:result['own_client']=own_client
    if command=='do' and args.save:result=_save(result,args.save)

    print(dumps(result,indent=2))
    return 0

def _save(answer, path):
    """Write the file an operation returned to a new file, as a Drive download or export gives it (data_base64) or a
    Gmail attachment does (data, base64url), and say where instead of printing its content."""
    result=answer.get('result',answer) if isinstance(answer,dict) else None
    encoded=result.get('data_base64') if isinstance(result,dict) else None
    if encoded is None and isinstance(result,dict) and isinstance(result.get('data'),str):
        encoded=result['data'].replace('-','+').replace('_','/')
    if not isinstance(encoded,str):raise CliError('invalid_input','This operation returned no file to save; run it without --save.')
    try:content=base64.b64decode(encoded+'='*(-len(encoded)%4),validate=True)
    except (ValueError,binascii.Error):raise CliError('invalid_response','The file Google returned could not be read.') from None
    try:
        # Readable by you alone, never through a link someone placed at the path.
        with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600),'wb') as target:
            target.write(content)
    except FileExistsError:raise CliError('invalid_input',f'{path} already exists; name a new file.') from None
    except OSError:raise CliError('invalid_input',f'{path} could not be written.') from None
    return {'saved':str(path),'bytes':len(content),**({'mime_type':result['mime_type']} if result.get('mime_type') else {})}
