// Static map of the Terraform layout (CLAUDE.md §4, docs/01-architecture.md): two env roots call one stack, which
// composes the modules. Hand-drawn SVG; update it when a module is added.

const MODULES: { name: string; note: string }[][] = [
  [
    { name: 'network', note: 'VPC, 2 AZs, endpoints' },
    { name: 'security', note: 'KMS key, Parameter Store' },
    { name: 'storage', note: '5 buckets' },
    { name: 'messaging', note: 'queues, DLQs, S3 events' },
    { name: 'metadata', note: 'DynamoDB ledger' },
  ],
  [
    { name: 'compute', note: 'cluster, ECR, task defs' },
    { name: 'worker_service', note: 'services, autoscaling' },
    { name: 'observability', note: 'alarms, dashboard, SNS' },
    { name: 'upload_api', note: 'Lambda, CodeDeploy canary' },
    { name: 'delivery', note: 'CloudFront, config.json' },
  ],
  [
    { name: 'malware_gate', note: 'GuardDuty, flag' },
    { name: 'backfill', note: 'Batch Ops, enqueue Lambda' },
    { name: 'realtime', note: 'WebSocket, stats' },
    { name: 'chaos', note: 'FIS, flag' },
  ],
];

export function ModuleDiagram() {
  const bw = 170;
  const bh = 46;
  const gx = 14;
  const x0 = 24;
  return (
    <svg className="modules" viewBox="0 0 984 330" role="img" aria-label="Terraform layout: environment roots call infra/stack, which composes the modules" data-testid="module-diagram">
      <g className="m-root">
        <rect x={x0} y={8} width={200} height={34} />
        <text x={x0 + 100} y={30} textAnchor="middle">
          envs/dev
        </text>
        <rect x={x0 + 218} y={8} width={200} height={34} className="dashed" />
        <text x={x0 + 318} y={30} textAnchor="middle">
          envs/staging
        </text>
        <path d={`M${x0 + 100},42 V62 H${x0 + 400} M${x0 + 318},42 V62`} className="m-link" />
      </g>
      <g>
        <rect x={x0} y={62} width={936} height={252} className="m-stack" />
        <text x={x0 + 10} y={82} className="m-stack-label">
          infra/stack: the whole environment, one module
        </text>
        {MODULES.map((row, r) =>
          row.map((m, c) => (
            <g key={m.name} transform={`translate(${x0 + 12 + c * (bw + gx)},${96 + r * 68})`} className="m-mod">
              <rect width={bw} height={bh} />
              <text x={8} y={19} className="m-name">
                {m.name}
              </text>
              <text x={8} y={36} className="m-note">
                {m.note}
              </text>
            </g>
          )),
        )}
        <g transform={`translate(${x0 + 12 + 4 * (bw + gx)},${96 + 2 * 68})`} className="m-mod">
          <text x={0} y={11} className="m-note">
            infra/bootstrap:
          </text>
          <text x={0} y={26} className="m-note">
            state, OIDC, CI roles,
          </text>
          <text x={0} y={41} className="m-note">
            applied once, by hand
          </text>
        </g>
      </g>
    </svg>
  );
}
