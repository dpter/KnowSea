import { get } from './client'
export interface DirectoryUser {
  id: string
  username: string
  display_name: string
  active: boolean
  main: string
  nodes: string[]
  roles: string[]
  level: string
  employee_no: string
  email: string
  position: string
  valid_to: string | null
}
export interface OrgNode {
  id: string
  code: string
  name: string
  kind: 'group' | 'org'
  active: boolean
  manager_id: string | null
  parent_id: string | null
  valid_to: string | null
  roles: string[]
}
export interface Role {
  id: string
  name: string
  permissions: string[]
  builtin: boolean
}
export interface Catalog {
  users: DirectoryUser[]
  nodes: OrgNode[]
  roles: Role[]
  levels: string[]
  kbs: { id: string; name: string }[]
  permissions: Record<string, string>
}
export const catalog = () => get<Catalog>('/access/catalog')
export const tiers: Record<string, string> = {
  ask: '仅问答',
  read: '可阅读',
  edit: '可编辑',
  manage: '可管理',
  owner: '负责人',
  deny: '拒绝访问',
}
export function principals(c: Catalog) {
  const options = [{ value: 'all', label: '企业全体成员' }]
  for (const n of c.nodes) {
    options.push({ value: `${n.kind}:${n.id}`, label: `${n.kind === 'group' ? '用户组' : '部门'} · ${n.name}` })
    if (n.kind === 'org') options.push({ value: `tree:${n.id}`, label: `部门 · ${n.name}（含下级）` })
  }
  for (const u of c.users)
    options.push({ value: `user:${u.id}`, label: `用户 · ${u.display_name || u.username} (${u.username})` })
  return options
}
