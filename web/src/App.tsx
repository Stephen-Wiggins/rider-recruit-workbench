import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  Descriptions,
  Divider,
  Drawer,
  Form,
  Input,
  InputNumber,
  Layout,
  List,
  Modal,
  Progress,
  Row,
  Segmented,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Timeline,
  Typography,
  Upload,
  Watermark,
  message,
} from "antd";
import {
  CalendarOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  EnvironmentOutlined,
  ExclamationCircleOutlined,
  EyeOutlined,
  LogoutOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
  TeamOutlined,
  UserSwitchOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import {
  ApiError,
  BookingOut,
  CandidateDetailOut,
  CandidateOut,
  DetokenizeResult,
  LeadImportSummary,
  OutboxEventOut,
  StaffProfile,
  StationOut,
  StationRecommendationOut,
  WebhookDeliveryOut,
  api,
  clearSession,
  getSavedUser,
  saveSession,
} from "./api";

const { Header, Content } = Layout;
const { Title, Text, Paragraph } = Typography;

const STATUS_META: Record<string, { label: string; color: string }> = {
  new: { label: "新线索", color: "default" },
  collecting: { label: "信息收集中", color: "processing" },
  complete: { label: "资料完整", color: "cyan" },
  booked: { label: "已约面试", color: "blue" },
  interviewed: { label: "已到站面试", color: "purple" },
  hired: { label: "已录用", color: "success" },
  rejected: { label: "不合适", color: "error" },
  handoff: { label: "人工跟进中", color: "warning" },
};

const BOOKING_STATUS_META: Record<string, { label: string; color: string }> = {
  booked: { label: "已预约", color: "blue" },
  cancelled: { label: "已取消", color: "default" },
  done: { label: "已完成面试", color: "success" },
  no_show: { label: "爽约", color: "error" },
};

const JOB_TYPE_LABEL: Record<string, string> = {
  fulltime: "全职",
  parttime: "兼职",
  undecided: "待定",
};

const HEALTH_CERT_LABEL: Record<string, string> = {
  holding: "已持有",
  processing: "办理中",
  none: "暂无",
  unknown: "未知",
};

function generateSynthetic100Leads(): Record<string, unknown>[] {
  const stations = ["ST-PD-01", "ST-PD-02", "ST-XH-01", "ST-JA-01", "ST-MH-01"];
  const areas = ["浦东新区张江镇", "浦东新区金桥镇", "徐汇区漕河泾街道", "静安区大宁路街道", "闵行区莘庄镇"];
  const channels = ["douyin_ad", "wechat_miniapp", "qrcode_station", "referral", "boss_channel"];
  const surnames = ["王", "李", "张", "刘", "陈", "杨", "黄", "赵", "吴", "周"];
  const leads: Record<string, unknown>[] = [];
  for (let i = 0; i < 80; i++) {
    leads.push({
      name: `${surnames[i % surnames.length]}合${String(i + 1).padStart(2, "0")}`,
      phone: `1390009${String(1000 + i)}`,
      birth_ym: `${1990 + (i % 15)}-${String((i % 12) + 1).padStart(2, "0")}`,
      area_text: areas[i % areas.length],
      job_type: i % 3 === 0 ? "parttime" : "fulltime",
      has_ebike: i % 4 !== 0,
      start_text: i % 2 === 0 ? "明天可到岗" : "本周内到岗",
      health_cert: i % 3 === 0 ? "processing" : "holding",
      source_channel: channels[i % channels.length],
      station_id: i % 5 === 4 ? null : stations[i % stations.length],
      intent_score: 65 + (i % 35),
    });
  }
  // Append 20 deliberate duplicates (total 100 rows)
  for (let d = 0; d < 20; d++) {
    leads.push({ ...leads[d] });
  }
  return leads;
}

export default function App() {
  const [user, setUser] = useState<StaffProfile | null>(() => getSavedUser());
  const [loginLoading, setLoginLoading] = useState(false);

  // Core data states
  const [activeTab, setActiveTab] = useState("candidates");
  const [candidates, setCandidates] = useState<CandidateOut[]>([]);
  const [candTotal, setCandTotal] = useState(0);
  const [stations, setStations] = useState<StationOut[]>([]);
  const [bookings, setBookings] = useState<BookingOut[]>([]);
  const [outboxEvents, setOutboxEvents] = useState<OutboxEventOut[]>([]);
  const [deliveries, setDeliveries] = useState<WebhookDeliveryOut[]>([]);
  const [loading, setLoading] = useState(false);

  // Filters
  const [onlyMine, setOnlyMine] = useState(false);
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [channelFilter, setChannelFilter] = useState<string | undefined>(undefined);
  const [stationFilter, setStationFilter] = useState<string | undefined>(undefined);
  const [searchQ, setSearchQ] = useState("");

  // Candidate Detail Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [detail, setDetail] = useState<CandidateDetailOut | null>(null);
  const [editForm] = Form.useForm();

  // One-time Detokenize Modal (plaintext NEVER cached in storage or candidate state!)
  const [detokOpen, setDetokOpen] = useState(false);
  const [detokReason, setDetokReason] = useState("");
  const [detokResult, setDetokResult] = useState<DetokenizeResult | null>(null);
  const [detokLoading, setDetokLoading] = useState(false);

  // Reject Modal (reason strictly required)
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState("");

  // Book Interview Modal
  const [bookOpen, setBookOpen] = useState(false);
  const [bookStationId, setBookStationId] = useState<string | undefined>(undefined);
  const [bookSlot, setBookSlot] = useState<string | undefined>(undefined);
  const [bookNotes, setBookNotes] = useState("");

  // Lead import
  const [importRuleMode, setImportRuleMode] = useState<string>("auto");
  const [importSummary, setImportSummary] = useState<LeadImportSummary | null>(null);

  // Schedule Day/Week view
  const [scheduleView, setScheduleView] = useState<"day" | "week">("week");
  const [selectedDay, setSelectedDay] = useState<string>(() => dayjs().format("YYYY-MM-DD"));

  // Station recommend tester
  const [recLat, setRecLat] = useState<number>(31.2047);
  const [recLng, setRecLng] = useState<number>(121.5986);
  const [recArea, setRecArea] = useState<string>("浦东");
  const [recommendations, setRecommendations] = useState<StationRecommendationOut[]>([]);

  const todayStr = useMemo(() => dayjs().format("YYYY-MM-DD"), []);

  const refreshAll = useCallback(async () => {
    if (!user) return;
    setLoading(true);
    try {
      const [candResp, stResp, bkResp, obResp, delResp] = await Promise.all([
        api.listCandidates({
          assigned_to_me: onlyMine,
          status: statusFilter,
          source_channel: channelFilter,
          station_id: stationFilter,
          q: searchQ,
          limit: 100,
        }),
        api.listStations(),
        api.listBookings(),
        api.listOutbox(),
        api.listDeliveries(),
      ]);
      setCandidates(candResp.items);
      setCandTotal(candResp.total);
      setStations(stResp);
      setBookings(bkResp);
      setOutboxEvents(obResp);
      setDeliveries(delResp);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        clearSession();
        setUser(null);
      } else {
        message.error(e instanceof Error ? e.message : "加载数据失败");
      }
    } finally {
      setLoading(false);
    }
  }, [user, onlyMine, statusFilter, channelFilter, stationFilter, searchQ]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  // Auto-clear one-time detokenized phone after 30s
  useEffect(() => {
    if (!detokResult) return;
    const timer = window.setTimeout(() => {
      setDetokResult(null);
      setDetokOpen(false);
    }, 30000);
    return () => window.clearTimeout(timer);
  }, [detokResult]);

  const handleLogin = async (values: { username: string; password: string }) => {
    setLoginLoading(true);
    try {
      const resp = await api.login(values.username, values.password);
      saveSession(resp);
      setUser(resp.user);
      message.success(`欢迎回来，${resp.user.name}（${resp.user.employee_no}）`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "登录失败");
    } finally {
      setLoginLoading(false);
    }
  };

  const openCandidateDetail = async (candidateId: string) => {
    try {
      const d = await api.getCandidate(candidateId);
      setDetail(d);
      editForm.setFieldsValue({
        birth_ym: d.birth_ym || "",
        area_text: d.area_text || "",
        job_type: d.job_type,
        has_ebike: d.has_ebike,
        start_text: d.start_text || "",
        health_cert: d.health_cert,
        station_id: d.station_id,
        intent_score: d.intent_score,
        edit_reason: "",
      });
      setDrawerOpen(true);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "加载候选人详情失败");
    }
  };

  const handleSaveFields = async () => {
    if (!detail) return;
    try {
      const vals = await editForm.validateFields();
      const updated = await api.patchCandidate(detail.id, {
        birth_ym: vals.birth_ym || null,
        area_text: vals.area_text || null,
        job_type: vals.job_type,
        has_ebike: vals.has_ebike,
        start_text: vals.start_text || null,
        health_cert: vals.health_cert,
        station_id: vals.station_id || null,
        intent_score: vals.intent_score,
        edit_reason: vals.edit_reason || "工作台字段修正",
      });
      setDetail(updated);
      editForm.setFieldValue("edit_reason", "");
      message.success("字段已更新并写入修改留痕");
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    }
  };

  const handleDetokenize = async () => {
    if (!detail) return;
    if (detokReason.trim().length < 2) {
      message.warning("请填写查看完整手机号的具体理由（至少 2 个字）");
      return;
    }
    setDetokLoading(true);
    try {
      const res = await api.detokenizePhone(detail.phone_token, detokReason.trim());
      setDetokResult(res);
      message.info("已通过保险箱审计放行（仅本次展示，不在前端缓存）");
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保险箱解密失败");
    } finally {
      setDetokLoading(false);
    }
  };

  const closeDetokModal = () => {
    setDetokOpen(false);
    setDetokReason("");
    setDetokResult(null);
  };

  const handleRejectSubmit = async () => {
    if (!detail) return;
    if (rejectReason.trim().length < 2) {
      message.warning("标记不合适必须填写明确理由（至少 2 个字）");
      return;
    }
    try {
      await api.changeStatus(detail.id, "rejected", rejectReason.trim());
      message.success("已标记不合适并记录理由与 Outbox 事件");
      setRejectOpen(false);
      setRejectReason("");
      await openCandidateDetail(detail.id);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "操作失败");
    }
  };

  const handleHandoff = async () => {
    if (!detail) return;
    try {
      await api.changeStatus(detail.id, "handoff", "专员主动转入人工跟进队列");
      message.success("已转人工跟进并触发 handoff.requested 事件");
      await openCandidateDetail(detail.id);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "流转失败");
    }
  };

  const handleConfirmBooking = async () => {
    if (!detail || !bookStationId || !bookSlot) {
      message.warning("请选择站点和可约时段");
      return;
    }
    try {
      // Ensure candidate can transition to booked; if new/collecting, move cleanly to complete first
      if (detail.status === "new") {
        await api.changeStatus(detail.id, "collecting", "工作台补充确认");
        await api.changeStatus(detail.id, "complete", "工作台核实资料完整");
      } else if (detail.status === "collecting") {
        await api.changeStatus(detail.id, "complete", "工作台核实资料完整");
      }
      await api.createBooking(detail.id, bookStationId, bookSlot, bookNotes || "专员工作台确认面试预约");
      message.success("面试预约已创建并原子扣减站点名额");
      setBookOpen(false);
      setBookNotes("");
      await openCandidateDetail(detail.id);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "预约失败");
    }
  };

  const handleSynthetic100Import = async () => {
    try {
      const leads = generateSynthetic100Leads();
      const summary = await api.importLeadsJson(importRuleMode, leads);
      setImportSummary(summary);
      message.success(`已处理 ${summary.total_rows} 条：新增 ${summary.imported_count}，去重 ${summary.duplicate_count}`);
      refreshAll();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "导入失败");
    }
  };

  const handleRecommendTest = async () => {
    try {
      const res = await api.recommendStations(recLat, recLng, recArea);
      setRecommendations(res);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "推荐查询失败");
    }
  };

  const filteredScheduleBookings = useMemo(() => {
    const base = dayjs(selectedDay);
    return bookings.filter((b) => {
      const d = dayjs(b.slot_start);
      if (scheduleView === "day") {
        return d.format("YYYY-MM-DD") === base.format("YYYY-MM-DD");
      }
      const diff = d.startOf("day").diff(base.startOf("day"), "day");
      return diff >= -1 && diff <= 6;
    });
  }, [bookings, scheduleView, selectedDay]);

  if (!user) {
    return (
      <Layout style={{ minHeight: "100vh", background: "#f0f4f8", justifyContent: "center", alignItems: "center", padding: 24 }}>
        <Card style={{ width: 420, boxShadow: "0 8px 28px rgba(15,98,254,0.1)" }}>
          <Space direction="vertical" size="middle" style={{ width: "100%" }}>
            <div style={{ textAlign: "center" }}>
              <SafetyCertificateOutlined style={{ fontSize: 36, color: "#0f62fe" }} />
              <Title level={4} style={{ marginTop: 8, marginBottom: 4 }}>
                骑手招聘工作台 · 任务 3/5
              </Title>
              <Text type="secondary">Contract v1 · Bearer JWT · 默认掩码 · 个人全页水印</Text>
            </div>
            <Form layout="vertical" onFinish={handleLogin} initialValues={{ username: "recruiter_zhang", password: "Demo@2026" }}>
              <Form.Item label="员工账号" name="username" rules={[{ required: true }]}>
                <Input placeholder="recruiter_zhang" />
              </Form.Item>
              <Form.Item label="密码" name="password" rules={[{ required: true }]}>
                <Input.Password placeholder="Demo@2026" />
              </Form.Item>
              <Button type="primary" htmlType="submit" block loading={loginLoading}>
                登录招聘工作台
              </Button>
            </Form>
            <Divider plain>合成演示账号（一键登录）</Divider>
            <Space wrap style={{ justifyContent: "center", width: "100%" }}>
              <Button size="small" onClick={() => handleLogin({ username: "recruiter_zhang", password: "Demo@2026" })}>
                张敏 (EMP-1001)
              </Button>
              <Button size="small" onClick={() => handleLogin({ username: "recruiter_li", password: "Demo@2026" })}>
                李强 (EMP-1002)
              </Button>
              <Button size="small" onClick={() => handleLogin({ username: "recruiter_wang", password: "Demo@2026" })}>
                王芳 (EMP-1003)
              </Button>
            </Space>
          </Space>
        </Card>
      </Layout>
    );
  }

  const watermarkText = `${user.name} · ${user.employee_no} · ${todayStr}`;

  return (
    <Watermark
      content={[watermarkText, "骑手招聘工作台 · 严禁截屏外传"]}
      font={{ color: "rgba(15, 23, 42, 0.14)", fontSize: 14 }}
      gap={[120, 90]}
      rotate={-22}
    >
      <Layout style={{ minHeight: "100vh", background: "#f5f7fa" }}>
        <Header
          style={{
            background: "#001529",
            color: "#fff",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: "0 24px",
          }}
        >
          <Space size="middle">
            <TeamOutlined style={{ fontSize: 20, color: "#69b1ff" }} />
            <Text strong style={{ color: "#fff", fontSize: 16 }}>
              骑手招聘工作台 · 任务 3/5
            </Text>
            <Tag color="blue">Contract v1</Tag>
            <Tag color="geekblue">个人水印：{watermarkText}</Tag>
          </Space>
          <Space>
            <Button icon={<ReloadOutlined />} size="small" onClick={refreshAll} loading={loading}>
              刷新
            </Button>
            <Button
              icon={<LogoutOutlined />}
              size="small"
              onClick={() => {
                clearSession();
                setUser(null);
              }}
            >
              退出
            </Button>
          </Space>
        </Header>

        <Content style={{ padding: 20, maxWidth: 1440, width: "100%", margin: "0 auto" }}>
          <Row gutter={16} style={{ marginBottom: 16 }}>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="候选人总数" value={candTotal} prefix={<TeamOutlined />} />
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic
                  title="有效面试预约"
                  value={bookings.filter((b) => b.status === "booked").length}
                  prefix={<CalendarOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic
                  title="站点剩余名额合计"
                  value={stations.reduce((acc, s) => acc + s.open_quota, 0)}
                  prefix={<EnvironmentOutlined />}
                />
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic
                  title="Outbox 事件数"
                  value={outboxEvents.length}
                  suffix={<Text type="secondary">条</Text>}
                  prefix={<SendOutlined />}
                />
              </Card>
            </Col>
          </Row>

          <Card>
            <Tabs
              activeKey={activeTab}
              onChange={setActiveTab}
              items={[
                {
                  key: "candidates",
                  label: "我的候选人",
                  children: (
                    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
                      <Space wrap>
                        <Space>
                          <Switch checked={onlyMine} onChange={setOnlyMine} />
                          <Text>仅看分配给我</Text>
                        </Space>
                        <Select
                          allowClear
                          placeholder="状态筛选"
                          style={{ width: 140 }}
                          value={statusFilter}
                          onChange={setStatusFilter}
                          options={Object.entries(STATUS_META).map(([k, v]) => ({ value: k, label: v.label }))}
                        />
                        <Select
                          allowClear
                          placeholder="来源渠道"
                          style={{ width: 150 }}
                          value={channelFilter}
                          onChange={setChannelFilter}
                          options={[
                            { value: "qrcode_station", label: "站点扫码" },
                            { value: "wechat_miniapp", label: "微信小程序" },
                            { value: "douyin_ad", label: "抖音投放" },
                            { value: "referral", label: "老骑手推荐" },
                            { value: "boss_channel", label: "招聘渠道" },
                            { value: "channel_import", label: "批量导入" },
                          ]}
                        />
                        <Select
                          allowClear
                          placeholder="意向站点"
                          style={{ width: 190 }}
                          value={stationFilter}
                          onChange={setStationFilter}
                          options={stations.map((s) => ({ value: s.id, label: `${s.name} (余${s.open_quota})` }))}
                        />
                        <Input.Search
                          placeholder="搜索掩码姓名/手机号/区域"
                          style={{ width: 230 }}
                          value={searchQ}
                          onChange={(e) => setSearchQ(e.target.value)}
                          onSearch={refreshAll}
                          allowClear
                        />
                      </Space>

                      <Table<CandidateOut>
                        rowKey="id"
                        size="small"
                        loading={loading}
                        dataSource={candidates}
                        pagination={{ pageSize: 10 }}
                        columns={[
                          {
                            title: "候选人（默认掩码）",
                            render: (_, r) => (
                              <Space direction="vertical" size={0}>
                                <Text strong>{r.name_masked}</Text>
                                <Text type="secondary" code>
                                  {r.phone_masked}
                                </Text>
                              </Space>
                            ),
                          },
                          {
                            title: "来源渠道",
                            dataIndex: "source_channel",
                            render: (v: string) => <Tag>{v}</Tag>,
                          },
                          {
                            title: "意向站点 / 区域",
                            render: (_, r) => (
                              <Space direction="vertical" size={0}>
                                <Text>{r.station_name || "待分配站点"}</Text>
                                <Text type="secondary" style={{ fontSize: 12 }}>
                                  {r.area_text || "-"}
                                </Text>
                              </Space>
                            ),
                          },
                          {
                            title: "状态",
                            dataIndex: "status",
                            render: (st: string) => {
                              const m = STATUS_META[st] || { label: st, color: "default" };
                              return <Tag color={m.color}>{m.label}</Tag>;
                            },
                          },
                          {
                            title: "意向度",
                            dataIndex: "intent_score",
                            width: 140,
                            render: (score: number) => (
                              <Progress percent={score} size="small" status={score >= 85 ? "success" : "normal"} />
                            ),
                          },
                          {
                            title: "负责专员",
                            render: (_, r) => (
                              <Space direction="vertical" size={0}>
                                <Text>{r.assigned_recruiter_name}</Text>
                                <Text type="secondary" style={{ fontSize: 11 }}>
                                  {r.assignment_rule}
                                </Text>
                              </Space>
                            ),
                          },
                          {
                            title: "操作",
                            render: (_, r) => (
                              <Button type="link" size="small" onClick={() => openCandidateDetail(r.id)}>
                                详情与审核
                              </Button>
                            ),
                          },
                        ]}
                      />
                    </Space>
                  ),
                },
                {
                  key: "leads",
                  label: "线索池与批量导入",
                  children: (
                    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
                      <Alert
                        type="info"
                        showIcon
                        message="支持 Excel (.xlsx) / CSV 批量上传与 JSON 接口导入，自动经任务 5 保险箱 mock 令牌化并按 phone_token 去重，支持按站点 / 区域 / 轮询分配。"
                      />
                      <Space wrap>
                        <Text strong>分配规则：</Text>
                        <Select
                          style={{ width: 220 }}
                          value={importRuleMode}
                          onChange={setImportRuleMode}
                          options={[
                            { value: "auto", label: "智能混合（站点→区域→轮询）" },
                            { value: "by_station", label: "按意向站点分配" },
                            { value: "by_area", label: "按意向区域分配" },
                            { value: "round_robin", label: "按专员轮询分配" },
                          ]}
                        />
                        <Upload
                          accept=".csv,.xlsx"
                          showUploadList={false}
                          beforeUpload={async (file) => {
                            try {
                              const res = await api.importLeadsFile(file, importRuleMode);
                              setImportSummary(res);
                              message.success(`导入完成：新增 ${res.imported_count}，去重 ${res.duplicate_count}`);
                              refreshAll();
                            } catch (e) {
                              message.error(e instanceof Error ? e.message : "上传导入失败");
                            }
                            return false;
                          }}
                        >
                          <Button icon={<CloudUploadOutlined />} type="primary">
                            上传 CSV / Excel (.xlsx)
                          </Button>
                        </Upload>
                        <Button onClick={handleSynthetic100Import}>一键导入 100 条合成线索（含 20 条重复）</Button>
                      </Space>

                      {importSummary && (
                        <Card size="small" title="最近一次批量导入回执">
                          <Descriptions bordered size="small" column={4}>
                            <Descriptions.Item label="分配规则">{importSummary.rule_mode}</Descriptions.Item>
                            <Descriptions.Item label="总行数">{importSummary.total_rows}</Descriptions.Item>
                            <Descriptions.Item label="去重后新增">
                              <Tag color="green">{importSummary.imported_count}</Tag>
                            </Descriptions.Item>
                            <Descriptions.Item label="手机号令牌去重">
                              <Tag color="orange">{importSummary.duplicate_count}</Tag>
                            </Descriptions.Item>
                            <Descriptions.Item label="专员分配明细" span={4}>
                              {Object.entries(importSummary.assigned_breakdown).map(([rec, cnt]) => (
                                <Tag key={rec} color="blue">
                                  {rec}: {cnt} 人
                                </Tag>
                              ))}
                            </Descriptions.Item>
                          </Descriptions>
                        </Card>
                      )}
                    </Space>
                  ),
                },
                {
                  key: "schedule",
                  label: "面试日程",
                  children: (
                    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
                      <Space wrap>
                        <Segmented
                          value={scheduleView}
                          onChange={(v) => setScheduleView(v as "day" | "week")}
                          options={[
                            { label: "日视图", value: "day" },
                            { label: "周视图", value: "week" },
                          ]}
                        />
                        <Input
                          type="date"
                          value={selectedDay}
                          onChange={(e) => setSelectedDay(e.target.value)}
                          style={{ width: 170 }}
                        />
                        <Text type="secondary">共 {filteredScheduleBookings.length} 场面试排期</Text>
                      </Space>
                      <Table<BookingOut>
                        rowKey="id"
                        size="small"
                        dataSource={filteredScheduleBookings}
                        columns={[
                          {
                            title: "预约时段",
                            dataIndex: "slot_start",
                            render: (v: string) => dayjs(v).format("YYYY-MM-DD HH:mm"),
                          },
                          {
                            title: "候选人（掩码）",
                            render: (_, r) => `${r.candidate_name_masked} (${r.candidate_phone_masked})`,
                          },
                          { title: "面试站点", dataIndex: "station_name" },
                          {
                            title: "状态",
                            dataIndex: "status",
                            render: (st: string) => {
                              const m = BOOKING_STATUS_META[st] || { label: st, color: "default" };
                              return <Tag color={m.color}>{m.label}</Tag>;
                            },
                          },
                          { title: "备注", dataIndex: "notes" },
                          {
                            title: "日程操作",
                            render: (_, r) =>
                              r.status === "booked" ? (
                                <Space size="small">
                                  <Button
                                    size="small"
                                    type="link"
                                    onClick={async () => {
                                      await api.patchBookingStatus(r.id, "done");
                                      message.success("已标记完成面试（候选人进入 interviewed）");
                                      refreshAll();
                                    }}
                                  >
                                    已到面
                                  </Button>
                                  <Button
                                    size="small"
                                    type="link"
                                    onClick={async () => {
                                      const nextSlot = dayjs(r.slot_start).add(1, "day").toISOString();
                                      await api.rescheduleBooking(r.id, nextSlot);
                                      message.success("已顺延改约至次日同时段");
                                      refreshAll();
                                    }}
                                  >
                                    改约+1天
                                  </Button>
                                  <Button
                                    size="small"
                                    type="link"
                                    danger
                                    onClick={async () => {
                                      await api.cancelBooking(r.id, "专员工作台取消并释放名额");
                                      message.success("已取消预约并释放 1 个站点名额");
                                      refreshAll();
                                    }}
                                  >
                                    取消
                                  </Button>
                                </Space>
                              ) : (
                                <Text type="secondary">-</Text>
                              ),
                          },
                        ]}
                      />
                    </Space>
                  ),
                },
                {
                  key: "stations",
                  label: "站点与名额管理",
                  children: (
                    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
                      <Table<StationOut>
                        rowKey="id"
                        size="small"
                        dataSource={stations}
                        pagination={false}
                        columns={[
                          { title: "站点编码", dataIndex: "id" },
                          { title: "站点名称", dataIndex: "name" },
                          { title: "行政区", dataIndex: "district" },
                          {
                            title: "坐标 (lat, lng)",
                            render: (_, r) => `${r.lat.toFixed(4)}, ${r.lng.toFixed(4)}`,
                          },
                          {
                            title: "剩余名额 / 总名额",
                            render: (_, r) => (
                              <Badge
                                status={r.open_quota > 0 ? "success" : "error"}
                                text={`${r.open_quota} / ${r.total_quota}`}
                              />
                            ),
                          },
                          {
                            title: "名额调整",
                            render: (_, r) => (
                              <Space>
                                <Button
                                  size="small"
                                  onClick={async () => {
                                    await api.patchStationQuota(r.id, r.open_quota + 1);
                                    message.success(`${r.name} 名额 +1`);
                                    refreshAll();
                                  }}
                                >
                                  +1 名额
                                </Button>
                                <Button
                                  size="small"
                                  disabled={r.open_quota <= 0}
                                  onClick={async () => {
                                    await api.patchStationQuota(r.id, Math.max(0, r.open_quota - 1));
                                    message.success(`${r.name} 名额 -1`);
                                    refreshAll();
                                  }}
                                >
                                  -1 名额
                                </Button>
                              </Space>
                            ),
                          },
                        ]}
                      />
                      <Card size="small" title="站点推荐试算（按距离与剩余名额排序）">
                        <Space wrap>
                          <Text>纬度:</Text>
                          <InputNumber value={recLat} step={0.01} onChange={(v) => setRecLat(Number(v || 31.2))} />
                          <Text>经度:</Text>
                          <InputNumber value={recLng} step={0.01} onChange={(v) => setRecLng(Number(v || 121.6))} />
                          <Input
                            placeholder="意向区域关键词"
                            value={recArea}
                            onChange={(e) => setRecArea(e.target.value)}
                            style={{ width: 160 }}
                          />
                          <Button type="primary" onClick={handleRecommendTest}>
                            计算推荐排序
                          </Button>
                        </Space>
                        {recommendations.length > 0 && (
                          <List
                            size="small"
                            style={{ marginTop: 12 }}
                            bordered
                            dataSource={recommendations}
                            renderItem={(item, i) => (
                              <List.Item>
                                <Space>
                                  <Tag color="blue">#{i + 1}</Tag>
                                  <Text strong>{item.name}</Text>
                                  <Text type="secondary">距离 {item.distance_km} km</Text>
                                  <Tag color={item.open_quota > 0 ? "green" : "red"}>剩余名额 {item.open_quota}</Tag>
                                  <Text type="secondary">可约时段 {item.available_slots.length} 个</Text>
                                </Space>
                              </List.Item>
                            )}
                          />
                        )}
                      </Card>
                    </Space>
                  ),
                },
                {
                  key: "outbox",
                  label: "事件 Outbox 与 Webhook",
                  children: (
                    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
                      <Space>
                        <Button
                          type="primary"
                          icon={<SendOutlined />}
                          onClick={async () => {
                            const stats = await api.dispatchOutbox();
                            message.success(`派发完成：已投递 ${stats.delivered}，失败待重试 ${stats.failed}`);
                            refreshAll();
                          }}
                        >
                          立即派发待发 Outbox 事件（HMAC-SHA256）
                        </Button>
                        <Text type="secondary">所有状态流转与预约变更均在同事务写入 Outbox，带 X-Webhook-Signature 与 X-Idempotency-Key</Text>
                      </Space>
                      <Table<OutboxEventOut>
                        rowKey="id"
                        size="small"
                        dataSource={outboxEvents}
                        pagination={{ pageSize: 8 }}
                        columns={[
                          { title: "事件类型", dataIndex: "event_type", render: (v: string) => <Tag color="geekblue">{v}</Tag> },
                          { title: "聚合 ID", dataIndex: "aggregate_id", ellipsis: true },
                          { title: "幂等键", dataIndex: "idempotency_key", ellipsis: true },
                          {
                            title: "状态",
                            dataIndex: "status",
                            render: (s: string) => (
                              <Tag color={s === "delivered" ? "green" : s === "pending" ? "blue" : "red"}>{s}</Tag>
                            ),
                          },
                          { title: "重试次数", render: (_, r) => `${r.attempts}/${r.max_attempts}` },
                          { title: "创建时间", dataIndex: "created_at", render: (v: string) => dayjs(v).format("MM-DD HH:mm:ss") },
                        ]}
                      />
                      {deliveries.length > 0 && (
                        <Table<WebhookDeliveryOut>
                          rowKey="id"
                          size="small"
                          title={() => "最近 Webhook 投递记录（HMAC 签名留痕）"}
                          dataSource={deliveries}
                          pagination={{ pageSize: 5 }}
                          columns={[
                            { title: "尝试序号", dataIndex: "attempt_no" },
                            { title: "HTTP 状态", dataIndex: "http_status" },
                            { title: "结果", dataIndex: "succeeded", render: (ok: boolean) => <Tag color={ok ? "green" : "red"}>{ok ? "成功" : "失败"}</Tag> },
                            { title: "HMAC 签名", dataIndex: "signature", ellipsis: true },
                            { title: "幂等键", dataIndex: "idempotency_key", ellipsis: true },
                          ]}
                        />
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </Card>
        </Content>

        {/* Candidate Detail Drawer (AC5) */}
        <Drawer
          title={detail ? `候选人详情：${detail.name_masked}（${detail.phone_masked}）` : "候选人详情"}
          width={680}
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          extra={
            detail && (
              <Space>
                <Button icon={<EyeOutlined />} onClick={() => setDetokOpen(true)}>
                  查看完整手机号
                </Button>
                <Button
                  type="primary"
                  disabled={detail.status === "hired" || detail.status === "rejected" || detail.status === "booked"}
                  onClick={() => {
                    const defaultStation = detail.station_id || stations[0]?.id;
                    setBookStationId(defaultStation);
                    const stObj = stations.find((s) => s.id === defaultStation);
                    setBookSlot(stObj?.available_slots[0]);
                    setBookOpen(true);
                  }}
                >
                  确认面试
                </Button>
                <Button
                  icon={<UserSwitchOutlined />}
                  disabled={detail.status === "hired" || detail.status === "rejected" || detail.status === "handoff"}
                  onClick={handleHandoff}
                >
                  转人工跟进
                </Button>
                <Button
                  danger
                  disabled={detail.status === "hired" || detail.status === "rejected"}
                  onClick={() => setRejectOpen(true)}
                >
                  标记不合适
                </Button>
              </Space>
            )
          }
        >
          {detail && (
            <Space direction="vertical" size="middle" style={{ width: "100%" }}>
              <Alert
                type="info"
                showIcon
                message={`当前状态：${STATUS_META[detail.status]?.label || detail.status} · 手机号令牌 ${detail.phone_token}`}
                description={detail.rejected_reason ? `不合适理由：${detail.rejected_reason}` : `对话摘要：${detail.dialog_summary}`}
              />

              <Card size="small" title="资格初筛建议（仅供参考，录用与淘汰始终由人确认）">
                <List
                  size="small"
                  dataSource={detail.qualification_checks}
                  renderItem={(chk) => (
                    <List.Item>
                      <Space>
                        {chk.mark === "✓" ? (
                          <CheckCircleOutlined style={{ color: "#52c41a" }} />
                        ) : (
                          <ExclamationCircleOutlined style={{ color: "#fa8c16" }} />
                        )}
                        <Tag color={chk.mark === "✓" ? "green" : "orange"}>{chk.mark}</Tag>
                        <Text strong>{chk.item}</Text>
                        <Text type="secondary">{chk.detail}</Text>
                      </Space>
                    </List.Item>
                  )}
                />
              </Card>

              <Card size="small" title="AI 建档字段（支持人工修正，所有修改自动留痕）">
                <Form form={editForm} layout="vertical" size="small">
                  <Row gutter={12}>
                    <Col span={12}>
                      <Form.Item label="出生年月 (YYYY-MM)" name="birth_ym">
                        <Input placeholder="1996-04" />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="意向区域（街道级）" name="area_text">
                        <Input placeholder="浦东新区张江镇" />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="工作类型" name="job_type">
                        <Select
                          options={Object.entries(JOB_TYPE_LABEL).map(([k, v]) => ({ value: k, label: v }))}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="食品健康证" name="health_cert">
                        <Select
                          options={Object.entries(HEALTH_CERT_LABEL).map(([k, v]) => ({ value: k, label: v }))}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="是否自带电动车" name="has_ebike">
                        <Select
                          allowClear
                          options={[
                            { value: true, label: "自带合规电动车" },
                            { value: false, label: "暂无车辆" },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="意向站点" name="station_id">
                        <Select
                          allowClear
                          options={stations.map((s) => ({ value: s.id, label: `${s.name} (余${s.open_quota})` }))}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="最快到岗时间" name="start_text">
                        <Input />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="意向度 (0-100)" name="intent_score">
                        <InputNumber min={0} max={100} style={{ width: "100%" }} />
                      </Form.Item>
                    </Col>
                    <Col span={24}>
                      <Form.Item label="修改备注（留痕原因）" name="edit_reason">
                        <Input placeholder="例如：电话复核确认自带国标电动车" />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Button type="primary" onClick={handleSaveFields}>
                    保存字段修正并留痕
                  </Button>
                </Form>
              </Card>

              <Card size="small" title={`字段修改与状态流转留痕 (${detail.field_audits.length})`}>
                {detail.field_audits.length === 0 ? (
                  <Text type="secondary">暂无人工修改记录</Text>
                ) : (
                  <Timeline
                    items={detail.field_audits.map((a) => ({
                      children: (
                        <div>
                          <Text strong>{a.operator_name}</Text> 修改 <Tag>{a.field_name}</Tag>：
                          <Text delete type="secondary">{a.old_value ?? "空"}</Text> → <Text mark>{a.new_value ?? "空"}</Text>
                          <div style={{ fontSize: 12, color: "#666" }}>
                            理由：{a.reason || "-"} · {dayjs(a.created_at).format("YYYY-MM-DD HH:mm:ss")}
                          </div>
                        </div>
                      ),
                    }))}
                  />
                )}
              </Card>
            </Space>
          )}
        </Drawer>

        {/* One-Time Detokenize Phone Modal (AC5) */}
        <Modal
          title="查看完整手机号（经任务 5 保险箱审计）"
          open={detokOpen}
          onCancel={closeDetokModal}
          footer={
            detokResult ? (
              <Button type="primary" onClick={closeDetokModal}>
                我已记下，立即清除关闭
              </Button>
            ) : (
              <Space>
                <Button onClick={closeDetokModal}>取消</Button>
                <Button
                  type="primary"
                  loading={detokLoading}
                  disabled={detokReason.trim().length < 2}
                  onClick={handleDetokenize}
                >
                  提交理由并获取（仅显示一次）
                </Button>
              </Space>
            )
          }
        >
          {!detokResult ? (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Alert
                type="warning"
                showIcon
                message="本次查看将调用 POST /api/v1/vault/detokenize 并写入不可篡改审计日志；明文仅在此弹窗临时展示一次，绝不写入浏览器缓存。"
              />
              <Input.TextArea
                rows={3}
                placeholder="请填写查看完整手机号的具体业务理由（必填，至少 2 个字，例如：电话通知到站面试时间）"
                value={detokReason}
                onChange={(e) => setDetokReason(e.target.value)}
              />
            </Space>
          ) : (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Alert type="error" showIcon message={detokResult.display_once_warning} description="30 秒后或关闭弹窗后立即销毁内存明文。" />
              <Card size="small" style={{ textAlign: "center", background: "#fffbe6" }}>
                <Text type="secondary">完整手机号（单次展示）</Text>
                <Title level={2} style={{ margin: "8px 0" }}>
                  {detokResult.value}
                </Title>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  保险箱审计流水号：{detokResult.audit_id}
                </Text>
              </Card>
            </Space>
          )}
        </Modal>

        {/* Reject Candidate Modal (AC5: reason strictly required) */}
        <Modal
          title="标记不合适（必须填写理由）"
          open={rejectOpen}
          onCancel={() => {
            setRejectOpen(false);
            setRejectReason("");
          }}
          okText="确认标记不合适"
          okButtonProps={{ danger: true, disabled: rejectReason.trim().length < 2 }}
          onOk={handleRejectSubmit}
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Paragraph type="secondary">
              淘汰决策必须由人工确认并写明合规理由（拒绝理由不得为空，将同步写入留痕审计与 Outbox 事件）。
            </Paragraph>
            <Input.TextArea
              rows={3}
              placeholder="请填写不合适理由（必填，至少 2 个字，例如：候选人期望跑单区域超出当前招聘站点覆盖范围）"
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
            />
          </Space>
        </Modal>

        {/* Confirm Interview / Book Station Modal */}
        <Modal
          title="确认面试并预约站点时段"
          open={bookOpen}
          onCancel={() => setBookOpen(false)}
          onOk={handleConfirmBooking}
          okText="确认预约（原子扣减名额）"
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Text strong>选择面试站点：</Text>
            <Select
              style={{ width: "100%" }}
              value={bookStationId}
              onChange={(sid) => {
                setBookStationId(sid);
                const stObj = stations.find((s) => s.id === sid);
                setBookSlot(stObj?.available_slots[0]);
              }}
              options={stations.map((s) => ({
                value: s.id,
                label: `${s.name}（剩余名额 ${s.open_quota}）`,
                disabled: s.open_quota <= 0,
              }))}
            />
            <Text strong>选择可约时段：</Text>
            <Select
              style={{ width: "100%" }}
              value={bookSlot}
              onChange={setBookSlot}
              options={(stations.find((s) => s.id === bookStationId)?.available_slots || []).map((sl) => ({
                value: sl,
                label: dayjs(sl).format("YYYY-MM-DD HH:mm"),
              }))}
            />
            <Input
              placeholder="面试备注（可选）"
              value={bookNotes}
              onChange={(e) => setBookNotes(e.target.value)}
            />
          </Space>
        </Modal>
      </Layout>
    </Watermark>
  );
}
