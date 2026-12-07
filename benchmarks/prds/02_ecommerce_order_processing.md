<!-- Source: https://github.com/markoverano/ecommerce-order-processing/blob/main/files/E-Commerce_Order_Processing_PRD.md -->

# E-Commerce Order Processing Platform
## Product Requirements Document

**Advanced .NET Backend Architecture Showcase**

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Problem Statement](#problem-statement)
3. [Solution Overview](#solution-overview)
4. [Architectural Patterns Integration](#architectural-patterns-integration)
5. [System Design](#system-design)
6. [Core Components](#core-components)
7. [Data Flow & Scenarios](#data-flow--scenarios)
8. [Technical Implementation Details](#technical-implementation-details)
9. [Deployment Architecture](#deployment-architecture)
10. [Testing Strategy](#testing-strategy)
11. [Success Metrics](#success-metrics)
12. [Implementation Roadmap](#implementation-roadmap)

---

## Executive Summary

This document outlines the design and implementation of a **production-grade e-commerce order processing platform** that integrates 10+ advanced architectural patterns into a cohesive, enterprise-ready .NET backend system.

The platform demonstrates mastery of:
- **Event-Driven Architecture (EDA)** – Decoupled, asynchronous service communication
- **Domain-Driven Design (DDD)** – Bounded contexts modeling business domains
- **CQRS** – Separated read/write models with optimized scaling
- **Saga Pattern** – Distributed transaction orchestration across services
- **Webhooks** – External system integration and real-time notifications
- **Circuit Breakers** – Resilience and fault tolerance
- **API Gateway** – Request routing, rate limiting, and centralized security
- **RabbitMQ & Azure Service Bus** – Multiple messaging transports with fallback capability
- **Docker & Kubernetes** – Containerization and orchestration at scale

This is a **portfolio piece** that showcases why and when each pattern adds value, not a system that implements patterns for their own sake.

### Key Objectives

✅ Integrate event-driven and domain-driven design to model complex business processes  
✅ Demonstrate CQRS separation for read/write optimization and scalability  
✅ Implement distributed saga orchestration for multi-step order workflows  
✅ Use webhooks and multiple message brokers for integration flexibility  
✅ Establish resilience patterns: circuit breakers, retries, and idempotency  
✅ Deploy containerized application on Kubernetes with proper observability  
✅ Showcase production-ready patterns: outbox pattern, dead-letter queues, saga compensations  

---

## Problem Statement

### Business Context

Modern e-commerce platforms must handle order processing across multiple independent systems:
- **Order Service** – Receives and validates orders
- **Payment Service** – Charges customer via payment gateway
- **Inventory Service** – Reserves/releases stock
- **Shipping Service** – Coordinates with carriers
- **Notification Service** – Sends emails and SMS

Each system is independently scalable, may experience failures, and processes orders concurrently.

### Business Challenges

1. **Multi-system coordination** – Orders span 5+ services; one failure should not lose the order
2. **Payment processor latency** – External payment API may take seconds or timeout
3. **Inventory atomicity** – Stock must be reserved with order confirmation (no overselling)
4. **Asynchronous partners** – Shipping and notification systems communicate via external APIs
5. **Resilience requirements** – Transient failures (network blips, service restarts) must not fail valid orders
6. **Audit & compliance** – Complete order history and immutable event trail required for regulators

### Technical Challenges

| Challenge | Traditional Solution | Our Approach |
|-----------|---------------------|--------------|
| Distributed transactions | Two-phase commit (XA) – slow, blocking | Saga pattern with compensating transactions |
| Coupling between services | Synchronous RPC calls | Asynchronous events via message broker |
| Idempotency | Application-level tracking | Idempotency keys + deduplication at message layer |
| Failure recovery | Manual rollback, human intervention | Automatic saga compensation logic |
| Read consistency | Eventual consistency conflicts | CQRS: separate optimized read models |
| Observability | Log aggregation per service | Correlation IDs + event tracing end-to-end |

---

## Solution Overview

### High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         API Gateway (Kong/Ocelot)               │
│  (Authentication, Rate Limiting, Request Routing, Circuit Breakers)
└────────────────┬────────────────────────────────────────────────┘
                 │
    ┌────────────┼────────────┬──────────────┬──────────────┐
    │            │            │              │              │
┌───▼────┐  ┌────▼───┐  ┌────▼────┐  ┌─────▼──┐  ┌────────▼──┐
│ Order  │  │Payment │  │Inventory│  │Shipping│  │Notification
│Service │  │Service │  │Service  │  │Service │  │Service     │
│(DDD)   │  │(DDD)   │  │(DDD)    │  │(DDD)   │  │(DDD)       │
└───┬────┘  └────┬───┘  └────┬────┘  └─────┬──┘  └────────┬──┘
    │            │            │              │              │
    └────────────┼────────────┼──────────────┼──────────────┘
                 │
        ┌────────▼────────┐
        │   Saga         │
        │   Orchestrator  │
        │   (Distributed  │
        │   Transactions) │
        └────────┬────────┘
                 │
    ┌────────────▼────────────┐
    │  Message Broker Layer   │
    │ ┌──────────────────────┐ │
    │ │  RabbitMQ (Primary)  │ │
    │ │  - Order Events      │ │
    │ │  - Saga Messages     │ │
    │ │  - Dead Letter Queue │ │
    │ └──────────────────────┘ │
    │ ┌──────────────────────┐ │
    │ │ Azure Service Bus    │ │
    │ │ (Failover/Extended)  │ │
    │ │ - Webhook Events     │ │
    │ │ - Cross-region       │ │
    │ └──────────────────────┘ │
    └────────────┬─────────────┘
                 │
    ┌────────────▼────────────┐
    │   Event Store (EF Core) │
    │   & Read Models (CQRS)  │
    │   ┌──────────────────┐  │
    │   │ Events (sourced) │  │
    │   │ Snapshots        │  │
    │   │ Outbox Pattern   │  │
    │   └──────────────────┘  │
    │   ┌──────────────────┐  │
    │   │ Read Projections │  │
    │   │ - Order View     │  │
    │   │ - Analytics      │  │
    │   └──────────────────┘  │
    └─────────────┬────────────┘
                  │
    ┌─────────────▼────────────┐
    │  External Integrations   │
    │  ┌────────────────────┐  │
    │  │ Webhooks           │  │
    │  │ - Stripe (Payment) │  │
    │  │ - FedEx (Shipping) │  │
    │  │ - Twilio (SMS)     │  │
    │  └────────────────────┘  │
    └──────────────────────────┘
```

### Why Each Pattern Is Here

| Pattern | Why Included | Benefit |
|---------|-------------|---------|
| **EDA** | Services are independent; they emit and consume events | Loose coupling, independent scaling |
| **DDD** | Order processing has distinct business domains | Clear responsibility boundaries, ubiquitous language |
| **CQRS** | Reads (order history) != writes (order processing) | Optimize each model separately; independent scaling |
| **Saga** | Orders span 5+ services; coordinate without XA | Resilient distributed transactions with compensation |
| **Webhooks** | External partners push notifications instead of polling | Real-time integration, reduced latency |
| **Circuit Breakers** | Payment API may fail; retry without degrading UX | Fail fast, degrade gracefully, auto-recovery |
| **API Gateway** | Single entry point for 5 microservices | Security, rate limiting, request routing |
| **RabbitMQ** | Primary event transport; fast, reliable | Low-latency message delivery |
| **Azure Service Bus** | Failover broker; handles temporary RabbitMQ downtime | HA, geographic distribution, DLQ support |
| **Docker** | Package microservices consistently | Dev/prod parity, simplified deployment |
| **Kubernetes** | Deploy, scale, and manage containers at scale | Auto-scaling, self-healing, declarative operations |

---

## Architectural Patterns Integration

### 1. Event-Driven Architecture (EDA)

**What:** Services communicate via events instead of synchronous RPC calls.

**How It Works Here:**

```
Order Service publishes:
  - OrderCreated
  - OrderConfirmed
  - OrderFailed

Payment Service listens for OrderCreated:
  - Charges customer
  - Publishes PaymentProcessed or PaymentFailed

Inventory Service listens for OrderCreated:
  - Reserves stock
  - Publishes StockReserved or OutOfStock

Saga Orchestrator listens for all events:
  - Coordinates compensation if any step fails
  - Publishes SagaCompleted or SagaCompensated
```

**Why EDA:**
- Order service doesn't know/care about payment details
- Payment failures don't block inventory from trying
- New services can subscribe to events without modifying existing code
- Supports non-linear order flow (e.g., partial shipments)

**Implementation:**
- RabbitMQ topic exchanges (OrderCreated → multiple subscribers)
- Azure Service Bus subscriptions (fan-out to multiple services)
- Event sourcing (immutable append-only log)
- Outbox pattern (transactional guarantees)

---

### 2. Domain-Driven Design (DDD)

**What:** Model business logic as distinct domains with clear boundaries (bounded contexts).

**Bounded Contexts in This System:**

```
Order Context:
  - Aggregates: Order, OrderItem
  - Value Objects: Money, OrderStatus
  - Domain Services: OrderValidationService
  - Repository: OrderRepository
  - Events: OrderCreated, OrderConfirmed, OrderFailed

Payment Context:
  - Aggregates: Payment, PaymentMethod
  - Value Objects: Amount, PaymentStatus
  - Domain Services: PaymentProcessorService (wraps Stripe)
  - Repository: PaymentRepository
  - Events: PaymentProcessed, PaymentFailed, PaymentRefunded

Inventory Context:
  - Aggregates: StockReservation, Product
  - Value Objects: SKU, Quantity
  - Domain Services: InventoryService
  - Repository: StockRepository
  - Events: StockReserved, StockReleased, OutOfStock

Shipping Context:
  - Aggregates: Shipment, ShipmentLine
  - Value Objects: TrackingNumber, Address
  - Domain Services: CarrierIntegrationService (FedEx, UPS)
  - Repository: ShipmentRepository
  - Events: ShipmentCreated, ShipmentDispatched, DeliveryConfirmed
```

**Why DDD:**
- Each domain evolves independently
- Business logic is explicit in domain objects (not scattered in DTOs)
- Ubiquitous language: developers, architects, and business owners speak the same language
- Clear invariants (e.g., Order can only be created with valid items)

**Implementation:**
- Aggregate roots enforce invariants
- Domain events capture what happened in the domain
- Repositories abstract data access per context
- Anti-Corruption Layers convert external data into domain models

---

### 3. CQRS (Command Query Responsibility Segregation)

**What:** Separate models for writing (Commands) and reading (Queries).

**Command Model (Write-optimized):**
```
CreateOrderCommand
  - Validates input
  - Enforces domain invariants
  - Publishes OrderCreated event
  - Writes to event store

Result: Event in append-only log
```

**Query Model (Read-optimized):**
```
GET /orders/{id}
  - Reads from denormalized OrderViewModelProjection
  - No domain logic, pure data
  - Consistent with eventual consistency

GET /analytics/orders-per-day
  - Reads from AnalyticsProjection
  - Optimized for reporting, not individual retrieval
  
Result: Lightning-fast responses (no aggregation)
```

**Why CQRS Here:**
- Command: `CreateOrder` writes 1 event + updates saga state
- Query: `GetOrderHistory` reads 100+ events + joins with payment/inventory—expensive!
- CQRS: Handle expensive reads separately with pre-computed projections
- Scaling: Write model handles 1000 orders/sec; read model optimized for analytics

**Implementation:**
- Commands → Event Store (write)
- Event handlers → Projections (read model updates)
- Eventual consistency between command and query
- Projections rebuilt on-demand or continuously

---

### 4. Saga Pattern

**What:** Choreograph distributed transactions across services using compensating actions.

**Order Processing Saga:**

```
Step 1: Create Order
  ├─ Order Service creates order
  ├─ Publishes OrderCreated
  └─ Moves to "AwaitingPayment" state

Step 2: Process Payment (Saga waits)
  ├─ Payment Service charges customer
  ├─ If SUCCESS → PublishPaymentProcessed
  └─ If FAIL → Saga triggers compensation

Step 3: Reserve Inventory (Saga waits)
  ├─ Inventory Service reserves stock
  ├─ If SUCCESS → PublishStockReserved
  └─ If FAIL → Saga triggers payment refund (compensation)

Step 4: Create Shipment (Saga waits)
  ├─ Shipping Service creates shipment
  ├─ If SUCCESS → PublishShipmentCreated
  └─ If FAIL → Saga triggers:
  │   ├─ Release inventory (Inventory compensation)
  │   ├─ Refund payment (Payment compensation)
  │   └─ Mark order as failed

Step 5: Notify Customer
  ├─ Notification Service sends order confirmation
  └─ Saga completes (SagaCompleted event)

If ANY step fails:
  → Compensating transactions run in REVERSE order
  → Order marked as CompensatedOrFailed
  → Audit trail shows exact failure point
```

**Why Saga Over 2PC:**
- 2PC: Locks across services, slow, requires all services online
- Saga: Compensating actions, eventual consistency, resilient to failures
- Each service owns its own data; saga coordinates
- No distributed locks = higher throughput

**Implementation:**
- **Orchestration Pattern:** Saga Orchestrator is a service managing state machine
- Events trigger orchestrator → orchestrator commands next service
- Dead-letter handling: failed sagas persist for manual intervention
- Idempotency: each saga action includes idempotency key

---

### 5. Webhooks

**What:** External systems push events to your system instead of polling.

**Examples in This System:**

```
Stripe Payment Webhook:
  POST /webhooks/payment/charge.succeeded
  {
    "id": "evt_123",
    "object": "event",
    "type": "charge.succeeded",
    "data": { "id": "ch_456", "amount": 9999, "currency": "usd" }
  }
  
  → OrderService receives
  → Publishes PaymentProcessed
  → Saga advances to next step

FedEx Shipment Webhook:
  POST /webhooks/shipping/status-changed
  {
    "tracking_number": "794630...",
    "status": "In Transit",
    "updated_at": "2025-04-25T10:30:00Z"
  }
  
  → ShippingService receives
  → Updates shipment status
  → Publishes ShipmentStatusChanged
  → Customer notified

Webhook Receiver Service:
  - Validates webhook signatures (Stripe, FedEx signatures)
  - Deduplicates (webhook retries)
  - Routes to correct bounded context
  - Publishes internal event (PaymentProcessed)
```

**Why Webhooks:**
- Real-time: payment result in seconds, not hours
- Efficient: provider pushes, we don't poll
- Webhook failures are retried by provider
- Idempotent handlers: duplicate webhooks don't cause problems

**Implementation:**
- Dedicated webhook receiver endpoints
- Signature verification (HMAC)
- Deduplication store (prevent duplicate charges)
- Idempotency keys in all webhook handlers
- Retry logic with exponential backoff

---

### 6. Circuit Breaker

**What:** Prevent cascading failures by failing fast when a service is down.

**Scenario:**

```
Without Circuit Breaker:
  Order → Payment API (TIMEOUT) → Order waits 30s → timeout
  Order → Payment API (TIMEOUT) → Order waits 30s → timeout
  ... × 1000 orders = 1000 hung connections = memory exhaustion

With Circuit Breaker:
  Order → Payment API (SUCCESS) → Circuit: CLOSED
  Order → Payment API (TIMEOUT) → Circuit: OPEN (fail fast)
  Order → Payment API → Circuit REJECTS → Order fails immediately
  [Backoff period]
  Order → Payment API (RETRY) → If SUCCESS, Circuit: HALF-OPEN then CLOSED
```

**Circuit States:**

| State | Behavior | Transition |
|-------|----------|-----------|
| **CLOSED** | Allow requests through | Error threshold exceeded → OPEN |
| **OPEN** | Reject requests (fail fast) | Wait timeout → HALF-OPEN |
| **HALF-OPEN** | Allow test request | Success → CLOSED, Fail → OPEN |

**Implementation (Polly Library):**
```csharp
var retryPolicy = Policy
  .Handle<HttpRequestException>()
  .OrResult<HttpResponseMessage>(r => !r.IsSuccessStatusCode)
  .WaitAndRetryAsync(retryCount: 3, sleepDurationProvider: /* exponential backoff */);

var circuitBreakerPolicy = Policy
  .Handle<HttpRequestException>()
  .OrResult<HttpResponseMessage>(r => !r.IsSuccessStatusCode)
  .CircuitBreakerAsync(handledEventsAllowedBeforeBreaking: 5, durationOfBreak: TimeSpan.FromSeconds(30));

var combinedPolicy = Policy.WrapAsync(retryPolicy, circuitBreakerPolicy);
```

---

### 7. API Gateway

**What:** Single entry point for all client requests; handles routing, authentication, rate limiting.

**Responsibilities:**

```
Request Flow:
  Client → API Gateway → Internal Services

API Gateway:
  1. Authenticate (JWT validation)
  2. Rate limit (per user, per IP)
  3. Route to correct service (Order → OrderService)
  4. Enforce circuit breaker (if backend down, return 503)
  5. Log request metadata (for audit)
  6. Transform response (client-specific format)

Example Routes:
  GET /orders → OrderService
  POST /orders → OrderService
  GET /orders/:id/payment → PaymentService
  GET /orders/:id/shipment → ShippingService
  POST /webhooks/stripe → Webhook Receiver
```

**Why API Gateway:**
- **Single security boundary:** authenticate once, not per service
- **Rate limiting:** prevent abuse
- **Versioning:** `GET /v1/orders` vs `GET /v2/orders`
- **Request transformation:** client expects different format than internal service
- **Monitoring:** track all external requests in one place
- **Circuit breaker:** if backend down, gateway returns 503 instantly

**Implementation:**
- **Kong** (open-source, runs on Kubernetes)
- **Ocelot** (C#, lightweight)
- **AWS API Gateway** (if on AWS)

---

### 8. & 9. RabbitMQ & Azure Service Bus

**Why Two Message Brokers?**

This is a portfolio choice to demonstrate knowledge of multiple messaging patterns:

```
Primary: RabbitMQ
  - High-throughput order events
  - Low latency (microseconds)
  - Topic exchanges for fan-out
  - Dead-letter queues for failed messages
  - Runs on Kubernetes cluster

Failover: Azure Service Bus
  - Geographic failover (if RabbitMQ pod crashes)
  - Durable subscriptions across regions
  - Advanced DLQ with TTL and forwarding
  - Webhook events (external integrations)
  - Topics for long-distance communication

Producer-side:
  1. Try publish to RabbitMQ
  2. If RabbitMQ timeout, fallback to Azure Service Bus
  3. Log switch (ops team investigates)

Consumer-side:
  - Some consumers read from RabbitMQ (fast)
  - Some read from Azure Service Bus (reliable)
  - Saga orchestrator consumes from both
```

**Why This Matters for Your Resume:**
- Shows you understand HA patterns
- Demonstrates knowledge of multiple messaging systems
- Explains trade-offs: throughput vs. reliability
- Real-world scenario: many enterprises use multiple brokers

---

## System Design

### Bounded Contexts & Microservices

#### Order Service
```
Responsibilities:
  - Create orders
  - Validate order items
  - Publish OrderCreated event
  - Track saga state
  
API Endpoints:
  POST /orders → CreateOrderCommand → OrderCreated event
  GET /orders/{id} → OrderQuery → OrderViewModel (from CQRS)
  GET /orders → OrdersListQuery → List of OrderViewModel
  
Domain Model:
  Order (Aggregate Root)
    - Id: OrderId
    - CustomerId: CustomerId
    - Items: List<OrderItem>
    - Status: OrderStatus (Pending, Confirmed, Failed, Compensated)
    - CreatedAt: DateTime
    - Version: int (for optimistic concurrency)
    
  OrderItem (Entity)
    - ProductId: ProductId
    - Quantity: int
    - UnitPrice: Money
    
  OrderStatus (Enum)
    - Pending → (awaiting payment)
    - Confirmed → (all steps successful)
    - Failed → (saga failed, not compensated)
    - Compensated → (saga failed, compensations ran)
    
Events:
  - OrderCreated
  - OrderConfirmed
  - OrderFailed
  - OrderCompensated (after failed saga)
```

#### Payment Service
```
Responsibilities:
  - Process payment via Stripe/Adyen
  - Implement retry logic
  - Publish PaymentProcessed or PaymentFailed
  - Handle refunds (compensation)
  
API Endpoints:
  POST /payments → ProcessPaymentCommand
  GET /payments/{id} → PaymentQuery
  POST /payments/{id}/refund → RefundCommand (compensation)
  
Domain Model:
  Payment (Aggregate Root)
    - Id: PaymentId
    - OrderId: OrderId
    - Amount: Money
    - Status: PaymentStatus (Pending, Processed, Failed, Refunded)
    - ProcessorReference: string (Stripe charge ID)
    - CreatedAt: DateTime
    - AttemptCount: int
    
Events:
  - PaymentProcessed
  - PaymentFailed
  - PaymentRefunded (compensation)
```

#### Inventory Service
```
Responsibilities:
  - Reserve stock for orders
  - Release stock (compensation)
  - Publish stock events
  
API Endpoints:
  POST /inventory/reserve → ReserveStockCommand
  POST /inventory/release → ReleaseStockCommand
  GET /inventory/{productId} → StockQuery
  
Domain Model:
  StockReservation (Aggregate Root)
    - Id: ReservationId
    - OrderId: OrderId
    - ProductId: ProductId
    - QuantityReserved: int
    - Status: ReservationStatus (Reserved, Released)
    - ExpiresAt: DateTime (2-hour hold)
    
  Product (Aggregate Root)
    - Id: ProductId
    - AvailableQuantity: int
    - ReservedQuantity: int
    
Events:
  - StockReserved
  - StockReleased (compensation)
  - OutOfStock (failure)
```

#### Shipping Service
```
Responsibilities:
  - Create shipments
  - Integrate with FedEx/UPS APIs
  - Publish shipment events
  - Handle cancellations (compensation)
  
API Endpoints:
  POST /shipments → CreateShipmentCommand
  GET /shipments/{id} → ShipmentQuery
  POST /shipments/{id}/cancel → CancelShipmentCommand (compensation)
  
Domain Model:
  Shipment (Aggregate Root)
    - Id: ShipmentId
    - OrderId: OrderId
    - Status: ShipmentStatus (Created, Dispatched, InTransit, Delivered, Cancelled)
    - TrackingNumber: string
    - CarrierReference: string (FedEx job ID)
    - CreatedAt: DateTime
    
Events:
  - ShipmentCreated
  - ShipmentDispatched
  - ShipmentCancelled (compensation)
  - DeliveryConfirmed (webhook from carrier)
```

#### Notification Service
```
Responsibilities:
  - Send order confirmations (email)
  - Send shipping updates (email, SMS)
  - Handle webhook events from Twilio
  
API Endpoints:
  POST /notifications → NotifyCommand
  GET /notifications/{id} → NotificationQuery (delivery status)
  
Domain Model:
  Notification (Aggregate Root)
    - Id: NotificationId
    - OrderId: OrderId
    - Type: NotificationType (OrderConfirmed, ShipmentDispatched, etc.)
    - Status: NotificationStatus (Pending, Sent, Delivered, Failed)
    - Recipient: Email/Phone
    
Events:
  - NotificationSent
  - NotificationDeliveryConfirmed (webhook from Twilio)
```

#### Saga Orchestrator Service
```
Responsibilities:
  - Maintain order processing saga state machine
  - Command next service based on previous event
  - Trigger compensations on failure
  - Persist saga state for recovery
  
State Machine:
  OrderCreated
    ↓
  [CommandPaymentService] → Wait for PaymentProcessed or PaymentFailed
    ├─ PaymentFailed → [SagaFailed] → Mark order failed
    └─ PaymentProcessed → [CommandInventoryService] → Reserve stock
        ├─ OutOfStock → [SagaCompensate] → Refund payment
        └─ StockReserved → [CommandShippingService] → Create shipment
            ├─ ShipmentFailed → [SagaCompensate] → Release stock, refund
            └─ ShipmentCreated → [CommandNotificationService] → Send confirmation
                └─ NotificationSent → [SagaComplete] → Mark order confirmed
                
Data Structure:
  OrderProcessingSaga
    - Id: SagaId
    - OrderId: OrderId
    - Status: SagaStatus (Running, Completed, Compensating, Compensated)
    - CurrentStep: SagaStep (PaymentPending, InventoryPending, etc.)
    - StartedAt: DateTime
    - CompletedAt: DateTime?
    - Events: List<SagaEvent> (audit trail)
```

---

## Data Flow & Scenarios

### Happy Path: Successful Order

```
1. Client: POST /orders
   {
     "customerId": "cust_123",
     "items": [
       { "productId": "prod_456", "quantity": 2 }
     ]
   }

2. API Gateway: Authenticate (JWT), rate limit, route to OrderService

3. OrderService (Write):
   - Create Order aggregate
   - Validate: items exist, customer valid
   - Publish OrderCreated event
   - Write Order + OrderCreated to event store
   - Return 202 Accepted with order ID

4. Event Handler: OrderCreated
   - Update OrderViewModel projection (CQRS read model)
   - Emit event to RabbitMQ topic
   - Store in outbox table (transactional guarantee)

5. RabbitMQ Topic: OrderCreated broadcast
   - PaymentService subscriber
   - InventoryService subscriber
   - SagaOrchestrator subscriber
   - NotificationService subscriber

6. SagaOrchestrator: Receives OrderCreated
   - Create OrderProcessingSaga state machine
   - Command: ProcessPayment(OrderId)
   - Store saga state (Running, PaymentPending)

7. PaymentService: Receives ProcessPayment command
   - Look up Order (CQRS query model)
   - Call Stripe API: charge($99.99)
   - Receive: charge_id = ch_789
   - Publish PaymentProcessed event
   - Write to event store

8. SagaOrchestrator: Receives PaymentProcessed
   - Update saga state: PaymentPending → InventoryPending
   - Command: ReserveStock(OrderId, Items)

9. InventoryService: Receives ReserveStock command
   - Look up Product stock
   - Create StockReservation aggregate
   - Publish StockReserved event
   - Write to event store

10. SagaOrchestrator: Receives StockReserved
    - Update saga state: InventoryPending → ShippingPending
    - Command: CreateShipment(OrderId, Address)

11. ShippingService: Receives CreateShipment command
    - Create Shipment aggregate
    - Call FedEx API: create_shipment()
    - Receive: tracking_number, job_id
    - Publish ShipmentCreated event
    - Write to event store

12. SagaOrchestrator: Receives ShipmentCreated
    - Update saga state: ShippingPending → NotificationPending
    - Command: NotifyCustomer(OrderId, "Order confirmed")

13. NotificationService: Receives NotifyCustomer command
    - Create Notification aggregate
    - Send email via Mailgun
    - Publish NotificationSent event

14. SagaOrchestrator: Receives NotificationSent
    - Update saga state: NotificationPending → Completed
    - Publish SagaCompleted event
    - Mark Order as Confirmed

15. Client: GET /orders/{orderId}
    - Query OrderViewModel (CQRS read model)
    - Response: { status: "Confirmed", items: [...], payment: {...}, shipment: {...} }

Timeline: 2-5 seconds total (asynchronous steps overlap)
```

### Failure Path: Payment Declined

```
1-6. Same as happy path (OrderCreated through SagaOrchestrator)

7. PaymentService: Receives ProcessPayment command
   - Call Stripe API: charge($99.99)
   - Receive: error_code = "card_declined"
   - Publish PaymentFailed event
   - Write to event store

8. SagaOrchestrator: Receives PaymentFailed
   - Update saga state: PaymentPending → Compensating
   - No compensations needed yet (nothing was reserved/shipped)
   - Update saga state: Compensating → Compensated
   - Publish OrderFailed event
   - Mark Order as CompensatedOrFailed

9. Client: GET /orders/{orderId}
    - Query OrderViewModel
    - Response: { status: "Failed", failureReason: "payment_declined", payment: { status: "Failed" } }

10. Notification Service (subscriber to OrderFailed):
    - Create Notification aggregate
    - Send email: "Your order could not be processed. Payment declined."
    - Publish NotificationSent event

Timeline: <1 second (fails fast at payment step)
```

### Compensation Path: Stock Unavailable

```
1-9. Same as happy path (OrderCreated through InventoryService)

9. InventoryService: Receives ReserveStock command
   - Look up Product stock: available = 0 (sold out)
   - Cannot reserve
   - Publish OutOfStock event (failure)
   - Write to event store

10. SagaOrchestrator: Receives OutOfStock
    - Update saga state: InventoryPending → Compensating
    - Command: RefundPayment(OrderId, payment_id)
    - Log compensation step

11. PaymentService: Receives RefundPayment command
    - Look up Payment (charge_id = ch_789)
    - Call Stripe API: refund(ch_789)
    - Receive: refund_id = ref_1000
    - Publish PaymentRefunded event (compensation)
    - Write to event store

12. SagaOrchestrator: Receives PaymentRefunded
    - Compensation step complete
    - Update saga state: Compensating → Compensated
    - Publish OrderCompensated event
    - Mark Order as CompensatedOrFailed

13. Client: GET /orders/{orderId}
    - Response: { status: "Failed", failureReason: "out_of_stock", payment: { status: "Refunded" } }

Timeline: ~2 seconds (payment succeeds, then stock fails, then refund)
Audit trail: OrderCreated → PaymentProcessed → OutOfStock → PaymentRefunded → OrderCompensated
```

---

## Technical Implementation Details

### Technology Stack

| Layer | Technology | Rationale |
|-------|-----------|-----------|
| **Language** | C# 13 / .NET 9 | Enterprise-grade, strongly typed, excellent async support |
| **Web Framework** | ASP.NET Core 9 | Built-in DI, middleware, performance |
| **Event Sourcing** | Event Store DB or EF Core | Immutable append-only log; EF Core for simplicity |
| **Message Broker** | RabbitMQ + Azure Service Bus | High throughput + geographic failover |
| **CQRS** | MediatR library | Clean request/response separation |
| **DDD** | Custom aggregates, value objects | Enforces domain logic |
| **Saga Orchestration** | MassTransit or custom state machine | Distributed transaction coordination |
| **API Gateway** | Kong or Ocelot | Centralized routing, rate limiting |
| **Resilience** | Polly library | Circuit breakers, retries, timeouts |
| **Containerization** | Docker | Consistent env across dev/test/prod |
| **Orchestration** | Kubernetes | Auto-scaling, self-healing, declarative |
| **Database** | PostgreSQL | ACID transactions, JSON for documents |
| **Caching** | Redis | Session storage, distributed cache |
| **Monitoring** | Prometheus + Grafana | Metrics, dashboards, alerting |
| **Logging** | Serilog + Elastic Stack | Structured logs, searchable audit trail |
| **Tracing** | Jaeger + OpenTelemetry | End-to-end request tracing |

### Project Structure

```
ECommerceOrderProcessing.sln
│
├── src/
│   ├── Infrastructure/
│   │   ├── ECommerceOrderProcessing.Infrastructure/
│   │   │   ├── Persistence/
│   │   │   │   ├── EventStore.cs (append-only log)
│   │   │   │   ├── OutboxPattern.cs (transactional guarantee)
│   │   │   │   └── PostgreSqlContext.cs (EF Core)
│   │   │   ├── Messaging/
│   │   │   │   ├── RabbitMqPublisher.cs
│   │   │   │   ├── AzureServiceBusPublisher.cs
│   │   │   │   ├── HybridPublisher.cs (tries RabbitMQ, falls back)
│   │   │   │   └── MessageConsumer.cs (worker)
│   │   │   ├── ExternalIntegrations/
│   │   │   │   ├── StripePaymentGateway.cs
│   │   │   │   ├── FedExShippingClient.cs
│   │   │   │   └── MailgunNotificationClient.cs
│   │   │   ├── CircuitBreakers/
│   │   │   │   └── PollyCircuitBreakerPolicy.cs
│   │   │   └── Webhooks/
│   │   │       ├── StripeWebhookHandler.cs
│   │   │       ├── FedExWebhookHandler.cs
│   │   │       └── WebhookSignatureValidator.cs
│   │   │
│   │   └── ECommerceOrderProcessing.Shared/
│   │       ├── Events/
│   │       │   ├── OrderCreated.cs
│   │       │   ├── PaymentProcessed.cs
│   │       │   ├── StockReserved.cs
│   │       │   └── ... (all domain events)
│   │       ├── Commands/
│   │       │   ├── CreateOrderCommand.cs
│   │       │   ├── ProcessPaymentCommand.cs
│   │       │   └── ...
│   │       ├── ValueObjects/
│   │       │   ├── Money.cs
│   │       │   ├── OrderId.cs
│   │       │   └── ...
│   │       └── Utilities/
│   │           ├── IdempotencyKey.cs
│   │           └── CorrelationId.cs
│   │
│   ├── OrderService/
│   │   ├── ECommerceOrderProcessing.OrderService.Domain/
│   │   │   ├── Aggregates/
│   │   │   │   ├── Order.cs (aggregate root)
│   │   │   │   └── OrderItem.cs (entity)
│   │   │   ├── Entities/
│   │   │   ├── ValueObjects/
│   │   │   ├── Events/
│   │   │   └── Repositories/
│   │   │       └── IOrderRepository.cs
│   │   │
│   │   ├── ECommerceOrderProcessing.OrderService.Application/
│   │   │   ├── Commands/
│   │   │   │   ├── CreateOrderCommandHandler.cs
│   │   │   │   └── ...
│   │   │   ├── Queries/
│   │   │   │   ├── GetOrderByIdQuery.cs
│   │   │   │   ├── GetOrdersQuery.cs
│   │   │   │   └── Handlers/
│   │   │   ├── Projections/
│   │   │   │   └── OrderViewModelProjection.cs (CQRS read model)
│   │   │   └── DTOs/
│   │   │       └── CreateOrderRequest.cs
│   │   │
│   │   ├── ECommerceOrderProcessing.OrderService.Infrastructure/
│   │   │   ├── Persistence/
│   │   │   │   ├── EfCoreOrderRepository.cs
│   │   │   │   └── OrderDbContext.cs
│   │   │   ├── EventHandlers/
│   │   │   │   └── OrderCreatedEventHandler.cs (publishes to message broker)
│   │   │   └── Messaging/
│   │   │       └── OrderEventPublisher.cs
│   │   │
│   │   └── ECommerceOrderProcessing.OrderService.Api/
│   │       ├── Controllers/
│   │       │   └── OrdersController.cs
│   │       ├── Startup.cs
│   │       ├── Program.cs
│   │       └── appsettings.json
│   │
│   ├── PaymentService/ (similar structure)
│   ├── InventoryService/ (similar structure)
│   ├── ShippingService/ (similar structure)
│   ├── NotificationService/ (similar structure)
│   │
│   └── SagaOrchestrator/
│       ├── Domain/
│       │   ├── OrderProcessingSaga.cs (state machine)
│       │   ├── SagaStep.cs (enum)
│       │   └── SagaEvent.cs
│       ├── Application/
│       │   ├── Handlers/
│       │   │   ├── OrderCreatedSagaHandler.cs
│       │   │   ├── PaymentProcessedSagaHandler.cs
│       │   │   ├── OutOfStockSagaHandler.cs (compensation trigger)
│       │   │   └── PaymentFailedSagaHandler.cs
│       │   └── Services/
│       │       └── SagaOrchestrationService.cs
│       ├── Infrastructure/
│       │   ├── Persistence/
│       │   │   └── SagaStateRepository.cs
│       │   └── Messaging/
│       │       └── SagaCommandPublisher.cs
│       └── Api/
│           ├── Controllers/
│           │   └── SagasController.cs (query saga state)
│           └── Program.cs
│
├── tests/
│   ├── ECommerceOrderProcessing.UnitTests/
│   │   ├── OrderServiceTests/
│   │   │   ├── OrderAggregateTests.cs (domain logic)
│   │   │   └── CreateOrderCommandHandlerTests.cs
│   │   ├── PaymentServiceTests/
│   │   ├── InventoryServiceTests/
│   │   └── SagaOrchestratorTests/
│   │       └── OrderProcessingSagaTests.cs (compensation scenarios)
│   │
│   ├── ECommerceOrderProcessing.IntegrationTests/
│   │   ├── OrderServiceIntegrationTests.cs
│   │   ├── SagaOrchestrationIntegrationTests.cs
│   │   ├── RabbitMqPublishingTests.cs
│   │   └── WebhookReceiverTests.cs
│   │
│   └── ECommerceOrderProcessing.EndToEndTests/
│       ├── OrderProcessingE2ETests.cs (happy path)
│       ├── OrderProcessingCompensationE2ETests.cs (failure scenarios)
│       └── Fixtures/
│           ├── RabbitMqFixture.cs (TestContainers)
│           ├── PostgreSqlFixture.cs (TestContainers)
│           └── StripeStubFixture.cs (Stripe test mode)
│
├── deploy/
│   ├── docker/
│   │   ├── Dockerfile (multi-stage)
│   │   ├── .dockerignore
│   │   └── docker-compose.yml (local dev)
│   │
│   ├── k8s/
│   │   ├── order-service/
│   │   │   ├── deployment.yaml
│   │   │   ├── service.yaml
│   │   │   ├── configmap.yaml (environment variables)
│   │   │   ├── secret.yaml (API keys)
│   │   │   └── hpa.yaml (auto-scaling)
│   │   ├── payment-service/
│   │   ├── inventory-service/
│   │   ├── shipping-service/
│   │   ├── notification-service/
│   │   ├── saga-orchestrator/
│   │   ├── rabbitmq/ (StatefulSet)
│   │   ├── postgresql/ (StatefulSet)
│   │   ├── redis/ (cache)
│   │   ├── prometheus/ (monitoring)
│   │   └── ingress.yaml (API Gateway)
│   │
│   ├── helm/ (optional, for templating)
│   │   └── ecommerce-platform/
│   │
│   └── scripts/
│       ├── deploy.sh
│       ├── rollback.sh
│       └── health-check.sh
│
└── docs/
    ├── ARCHITECTURE.md (system design)
    ├── API.md (endpoint documentation)
    ├── SAGA_FLOWS.md (state machine diagrams)
    ├── DEPLOYMENT.md (K8s setup)
    ├── TROUBLESHOOTING.md (common issues)
    └── DECISION_LOG.md (why each pattern was chosen)
```

### Event Sourcing Implementation

```csharp
// Domain Event (immutable)
public abstract class DomainEvent
{
    public Guid AggregateId { get; set; }
    public int Version { get; set; }
    public DateTime Timestamp { get; set; }
    public string CorrelationId { get; set; } // for tracing
}

public class OrderCreated : DomainEvent
{
    public Guid CustomerId { get; set; }
    public decimal TotalAmount { get; set; }
    public List<OrderItemData> Items { get; set; }
}

// Event Store (append-only)
public interface IEventStore
{
    Task AppendEventAsync(Guid aggregateId, DomainEvent @event);
    Task<List<DomainEvent>> GetEventsAsync(Guid aggregateId);
    Task<List<DomainEvent>> GetEventsSinceAsync(DateTime timestamp);
}

// Aggregate Root (applies events to itself)
public class Order : AggregateRoot
{
    public Guid CustomerId { get; private set; }
    public OrderStatus Status { get; private set; }
    public List<OrderItem> Items { get; private set; } = new();
    public decimal TotalAmount { get; private set; }

    public static Order Create(Guid customerId, List<OrderItem> items, decimal totalAmount)
    {
        var order = new Order();
        order.ApplyEvent(new OrderCreated
        {
            AggregateId = Guid.NewGuid(),
            CustomerId = customerId,
            Items = items.Select(i => new OrderItemData { ... }).ToList(),
            TotalAmount = totalAmount,
            Timestamp = DateTime.UtcNow
        });
        return order;
    }

    public void Apply(OrderCreated @event)
    {
        Id = @event.AggregateId;
        CustomerId = @event.CustomerId;
        Items = @event.Items.Select(i => new OrderItem(i.ProductId, i.Quantity, i.UnitPrice)).ToList();
        TotalAmount = @event.TotalAmount;
        Status = OrderStatus.Pending;
    }

    public void Confirm()
    {
        if (Status != OrderStatus.Pending) throw new InvalidOperationException();
        ApplyEvent(new OrderConfirmed { AggregateId = Id, Timestamp = DateTime.UtcNow });
    }

    public void Apply(OrderConfirmed @event)
    {
        Status = OrderStatus.Confirmed;
    }
}

// Repository (loads aggregate from events)
public class EfCoreOrderRepository : IOrderRepository
{
    private readonly IEventStore _eventStore;

    public async Task<Order> GetByIdAsync(Guid orderId)
    {
        var events = await _eventStore.GetEventsAsync(orderId);
        if (!events.Any()) throw new OrderNotFoundException(orderId);

        var order = new Order();
        foreach (var @event in events)
        {
            order.ApplyEvent(@event); // Replay events to restore state
        }
        return order;
    }

    public async Task SaveAsync(Order order)
    {
        foreach (var @event in order.UncommittedEvents)
        {
            await _eventStore.AppendEventAsync(order.Id, @event);
        }
        order.ClearUncommittedEvents();
    }
}
```

### CQRS Implementation

```csharp
// Command: request to change state
public class CreateOrderCommand : IRequest<OrderCreatedResponse>
{
    public Guid CustomerId { get; set; }
    public List<OrderItemRequest> Items { get; set; }
}

// Handler: processes command, publishes events
public class CreateOrderCommandHandler : IRequestHandler<CreateOrderCommand, OrderCreatedResponse>
{
    private readonly IOrderRepository _orderRepository;
    private readonly IMediator _mediator;

    public async Task<OrderCreatedResponse> Handle(CreateOrderCommand request, CancellationToken ct)
    {
        // Validate
        var items = request.Items.Select(i => new OrderItem(...)).ToList();
        
        // Create aggregate
        var order = Order.Create(request.CustomerId, items, totalAmount);
        
        // Save to event store
        await _orderRepository.SaveAsync(order);
        
        // Publish events (internal handlers update read model, send to message broker)
        foreach (var @event in order.UncommittedEvents)
        {
            await _mediator.Publish(@event);
        }
        
        return new OrderCreatedResponse { OrderId = order.Id };
    }
}

// Query: request to read state (no side effects)
public class GetOrderByIdQuery : IRequest<OrderViewModel>
{
    public Guid OrderId { get; set; }
}

// Handler: reads from read model (optimized, denormalized)
public class GetOrderByIdQueryHandler : IRequestHandler<GetOrderByIdQuery, OrderViewModel>
{
    private readonly IOrderReadModelRepository _readModel;

    public async Task<OrderViewModel> Handle(GetOrderByIdQuery request, CancellationToken ct)
    {
        // Direct read from denormalized table (no aggregation)
        return await _readModel.GetByIdAsync(request.OrderId);
    }
}

// Event Handler: updates read model (eventual consistency)
public class OrderCreatedEventHandler : INotificationHandler<OrderCreated>
{
    private readonly OrderDbContext _dbContext;

    public async Task Handle(OrderCreated @event, CancellationToken ct)
    {
        var viewModel = new OrderViewModel
        {
            Id = @event.AggregateId,
            CustomerId = @event.CustomerId,
            Status = OrderStatus.Pending,
            CreatedAt = @event.Timestamp
        };
        
        _dbContext.OrderViewModels.Add(viewModel);
        await _dbContext.SaveChangesAsync(ct);
        
        // Also publish to message broker (outbox pattern ensures transactional guarantee)
    }
}
```

### Saga Orchestration

```csharp
// State Machine: defines saga workflow
public class OrderProcessingSaga : IAggregateRoot
{
    public Guid Id { get; set; }
    public Guid OrderId { get; set; }
    public SagaStatus Status { get; set; } // Running, Completed, Compensating, Compensated
    public SagaStep CurrentStep { get; set; }
    public List<SagaEvent> Events { get; set; } = new();

    public void Start(Guid orderId)
    {
        OrderId = orderId;
        Status = SagaStatus.Running;
        CurrentStep = SagaStep.PaymentPending;
    }

    public void OnPaymentProcessed()
    {
        if (CurrentStep != SagaStep.PaymentPending) throw new InvalidOperationException();
        CurrentStep = SagaStep.InventoryPending;
        Events.Add(new SagaEvent { Step = SagaStep.PaymentPending, Status = "Success" });
    }

    public void OnPaymentFailed()
    {
        if (CurrentStep != SagaStep.PaymentPending) throw new InvalidOperationException();
        Status = SagaStatus.Compensated;
        Events.Add(new SagaEvent { Step = SagaStep.PaymentPending, Status = "Failed" });
    }

    public void OnOutOfStock()
    {
        if (CurrentStep != SagaStep.InventoryPending) throw new InvalidOperationException();
        Status = SagaStatus.Compensating;
        CurrentStep = SagaStep.PaymentCompensation;
        Events.Add(new SagaEvent { Step = SagaStep.InventoryPending, Status = "OutOfStock", Compensation = "RefundPayment" });
    }
}

// Saga Orchestrator Service
public class SagaOrchestrationService
{
    private readonly ISagaRepository _sagaRepository;
    private readonly ICommandPublisher _commandPublisher;

    public async Task HandleOrderCreated(OrderCreated @event)
    {
        var saga = new OrderProcessingSaga();
        saga.Start(@event.AggregateId);
        
        await _sagaRepository.SaveAsync(saga);
        
        // Command Payment Service
        await _commandPublisher.PublishAsync(new ProcessPaymentCommand
        {
            OrderId = @event.AggregateId,
            Amount = @event.TotalAmount
        });
    }

    public async Task HandlePaymentProcessed(PaymentProcessed @event)
    {
        var saga = await _sagaRepository.GetByOrderIdAsync(@event.OrderId);
        saga.OnPaymentProcessed();
        
        await _sagaRepository.SaveAsync(saga);
        
        // Command Inventory Service
        await _commandPublisher.PublishAsync(new ReserveStockCommand
        {
            OrderId = @event.OrderId,
            Items = ... // from Order aggregate
        });
    }

    public async Task HandleOutOfStock(OutOfStock @event)
    {
        var saga = await _sagaRepository.GetByOrderIdAsync(@event.OrderId);
        saga.OnOutOfStock();
        
        await _sagaRepository.SaveAsync(saga);
        
        // Compensation: Refund Payment
        await _commandPublisher.PublishAsync(new RefundPaymentCommand
        {
            OrderId = @event.OrderId,
            PaymentId = ... // lookup from read model
        });
    }
}
```

### Circuit Breaker with Polly

```csharp
public class PaymentGatewayClient
{
    private readonly HttpClient _httpClient;
    private readonly IAsyncPolicy<HttpResponseMessage> _policy;

    public PaymentGatewayClient(HttpClient httpClient)
    {
        _httpClient = httpClient;
        
        // Retry: exponential backoff
        var retryPolicy = Policy
            .Handle<HttpRequestException>()
            .Or<OperationCanceledException>()
            .OrResult<HttpResponseMessage>(r => !r.IsSuccessStatusCode)
            .WaitAndRetryAsync(
                retryCount: 3,
                sleepDurationProvider: attempt => TimeSpan.FromMilliseconds(Math.Pow(2, attempt) * 100),
                onRetry: (outcome, timespan, retryCount, context) =>
                {
                    _logger.LogWarning($"Retry {retryCount} after {timespan.TotalMilliseconds}ms");
                });

        // Circuit Breaker: fail fast when Stripe is down
        var circuitBreakerPolicy = Policy
            .Handle<HttpRequestException>()
            .OrResult<HttpResponseMessage>(r => (int)r.StatusCode >= 500)
            .CircuitBreakerAsync<HttpResponseMessage>(
                handledEventsAllowedBeforeBreaking: 5,
                durationOfBreak: TimeSpan.FromSeconds(30),
                onBreak: (outcome, timespan) =>
                {
                    _logger.LogError($"Circuit breaker opened for {timespan.TotalSeconds}s");
                },
                onReset: () =>
                {
                    _logger.LogInformation("Circuit breaker reset");
                });

        // Timeout: don't wait more than 10 seconds
        var timeoutPolicy = Policy.TimeoutAsync<HttpResponseMessage>(TimeSpan.FromSeconds(10));

        // Combine all policies
        _policy = Policy.WrapAsync(retryPolicy, circuitBreakerPolicy, timeoutPolicy);
    }

    public async Task<ChargeResponse> ChargeAsync(string customerId, decimal amount)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, "/v1/charges")
        {
            Content = new StringContent($"amount={amount}&customer_id={customerId}")
        };

        // Execute with all policies applied
        var response = await _policy.ExecuteAsync(async () =>
            await _httpClient.SendAsync(request));

        return JsonSerializer.Deserialize<ChargeResponse>(await response.Content.ReadAsStringAsync());
    }
}
```

---

## Deployment Architecture

### Docker

```dockerfile
# Multi-stage build for small image size
FROM mcr.microsoft.com/dotnet/sdk:9.0 AS build
WORKDIR /src

COPY ["src/ECommerceOrderProcessing.OrderService.Api/ECommerceOrderProcessing.OrderService.Api.csproj", "OrderService/"]
COPY ["src/ECommerceOrderProcessing.Infrastructure/ECommerceOrderProcessing.Infrastructure.csproj", "Infrastructure/"]
COPY ["src/ECommerceOrderProcessing.Shared/ECommerceOrderProcessing.Shared.csproj", "Shared/"]

RUN dotnet restore "OrderService/ECommerceOrderProcessing.OrderService.Api.csproj"

COPY . .
WORKDIR "/src/OrderService"
RUN dotnet build "ECommerceOrderProcessing.OrderService.Api.csproj" -c Release -o /app/build

FROM build AS publish
RUN dotnet publish "ECommerceOrderProcessing.OrderService.Api.csproj" -c Release -o /app/publish

FROM mcr.microsoft.com/dotnet/aspnet:9.0 AS runtime
WORKDIR /app
COPY --from=publish /app/publish .

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD curl -f http://localhost/health || exit 1

ENTRYPOINT ["dotnet", "ECommerceOrderProcessing.OrderService.Api.dll"]
```

### Kubernetes Deployment

```yaml
# order-service/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: order-service
  labels:
    app: order-service
spec:
  replicas: 3 # High availability
  selector:
    matchLabels:
      app: order-service
  template:
    metadata:
      labels:
        app: order-service
    spec:
      containers:
      - name: order-service
        image: ecommerce-order-service:latest
        ports:
        - containerPort: 80
        env:
        - name: ASPNETCORE_ENVIRONMENT
          value: "Production"
        - name: RABBITMQ_HOST
          valueFrom:
            configMapKeyRef:
              name: messaging-config
              key: rabbitmq-host
        - name: DATABASE_CONNECTION_STRING
          valueFrom:
            secretKeyRef:
              name: db-credentials
              key: connection-string
        - name: STRIPE_API_KEY
          valueFrom:
            secretKeyRef:
              name: payment-secrets
              key: stripe-api-key
        livenessProbe:
          httpGet:
            path: /health/live
            port: 80
          initialDelaySeconds: 30
          periodSeconds: 10
        readinessProbe:
          httpGet:
            path: /health/ready
            port: 80
          initialDelaySeconds: 10
          periodSeconds: 5
        resources:
          requests:
            memory: "256Mi"
            cpu: "250m"
          limits:
            memory: "512Mi"
            cpu: "500m"
---
# order-service/service.yaml
apiVersion: v1
kind: Service
metadata:
  name: order-service
spec:
  selector:
    app: order-service
  ports:
  - protocol: TCP
    port: 80
    targetPort: 80
  type: ClusterIP
---
# order-service/hpa.yaml (autoscaling)
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: order-service-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: order-service
  minReplicas: 3
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: Utilization
        averageUtilization: 80
```

### RabbitMQ & PostgreSQL (StatefulSet)

```yaml
# rabbitmq/statefulset.yaml
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: rabbitmq
spec:
  serviceName: rabbitmq
  replicas: 3 # Cluster for HA
  selector:
    matchLabels:
      app: rabbitmq
  template:
    metadata:
      labels:
        app: rabbitmq
    spec:
      containers:
      - name: rabbitmq
        image: rabbitmq:3.12-management
        ports:
        - containerPort: 5672
          name: amqp
        - containerPort: 15672
          name: management
        env:
        - name: RABBITMQ_DEFAULT_USER
          valueFrom:
            secretKeyRef:
              name: rabbitmq-credentials
              key: username
        - name: RABBITMQ_DEFAULT_PASS
          valueFrom:
            secretKeyRef:
              name: rabbitmq-credentials
              key: password
        - name: RABBITMQ_ERLANG_COOKIE
          valueFrom:
            secretKeyRef:
              name: rabbitmq-credentials
              key: erlang-cookie
        volumeMounts:
        - name: rabbitmq-data
          mountPath: /var/lib/rabbitmq
  volumeClaimTemplates:
  - metadata:
      name: rabbitmq-data
    spec:
      accessModes: [ "ReadWriteOnce" ]
      storageClassName: fast-ssd
      resources:
        requests:
          storage: 10Gi
---
# postgresql/statefulset.yaml
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: postgresql
spec:
  serviceName: postgresql
  replicas: 1
  selector:
    matchLabels:
      app: postgresql
  template:
    metadata:
      labels:
        app: postgresql
    spec:
      containers:
      - name: postgresql
        image: postgres:16-alpine
        ports:
        - containerPort: 5432
        env:
        - name: POSTGRES_PASSWORD
          valueFrom:
            secretKeyRef:
              name: postgres-credentials
              key: password
        volumeMounts:
        - name: postgres-data
          mountPath: /var/lib/postgresql/data
  volumeClaimTemplates:
  - metadata:
      name: postgres-data
    spec:
      accessModes: [ "ReadWriteOnce" ]
      storageClassName: fast-ssd
      resources:
        requests:
          storage: 50Gi
```

---

## Testing Strategy

### Unit Tests (Domain Logic)

```csharp
[TestClass]
public class OrderAggregateTests
{
    [TestMethod]
    public void Create_WithValidItems_PublishesOrderCreated()
    {
        // Arrange
        var customerId = Guid.NewGuid();
        var items = new[] { new OrderItem(Guid.NewGuid(), 2, Money.Create(99.99m)) };
        var expectedTotal = Money.Create(199.98m);

        // Act
        var order = Order.Create(customerId, items, expectedTotal);

        // Assert
        Assert.AreEqual(OrderStatus.Pending, order.Status);
        var @event = order.UncommittedEvents.OfType<OrderCreated>().Single();
        Assert.AreEqual(customerId, @event.CustomerId);
        Assert.AreEqual(expectedTotal.Amount, @event.TotalAmount);
    }

    [TestMethod]
    public void Confirm_WhenNotPending_ThrowsInvalidOperationException()
    {
        // Arrange
        var order = CreateConfirmedOrder();

        // Act & Assert
        Assert.ThrowsException<InvalidOperationException>(() => order.Confirm());
    }
}

[TestClass]
public class CreateOrderCommandHandlerTests
{
    [TestMethod]
    public async Task Handle_WithValidCommand_SavesOrderAndPublishesEvent()
    {
        // Arrange
        var mockRepository = new Mock<IOrderRepository>();
        var mockMediator = new Mock<IMediator>();
        var handler = new CreateOrderCommandHandler(mockRepository.Object, mockMediator.Object);
        var command = new CreateOrderCommand { CustomerId = Guid.NewGuid(), Items = [...] };

        // Act
        var result = await handler.Handle(command, CancellationToken.None);

        // Assert
        mockRepository.Verify(r => r.SaveAsync(It.IsAny<Order>()), Times.Once);
        mockMediator.Verify(m => m.Publish(It.IsAny<OrderCreated>(), It.IsAny<CancellationToken>()), Times.Once);
        Assert.IsNotNull(result.OrderId);
    }
}
```

### Integration Tests (Multiple Components)

```csharp
[TestClass]
public class OrderServiceIntegrationTests : IAsyncLifetime
{
    private readonly PostgreSqlFixture _postgresqlFixture = new();
    private readonly RabbitMqFixture _rabbitmqFixture = new();
    private IOrderService _orderService;

    public async Task InitializeAsync()
    {
        await _postgresqlFixture.InitializeAsync();
        await _rabbitmqFixture.InitializeAsync();
        
        _orderService = new OrderService(
            new EfCoreOrderRepository(_postgresqlFixture.DbContext),
            new RabbitMqPublisher(_rabbitmqFixture.Connection));
    }

    public async Task DisposeAsync()
    {
        await _postgresqlFixture.DisposeAsync();
        await _rabbitmqFixture.DisposeAsync();
    }

    [TestMethod]
    public async Task CreateOrder_PublishesEventToRabbitMq()
    {
        // Arrange
        var command = new CreateOrderCommand { CustomerId = Guid.NewGuid(), Items = [...] };
        var eventReceived = new TaskCompletionSource<OrderCreated>();
        
        _rabbitmqFixture.SubscribeTo<OrderCreated>(e => eventReceived.SetResult(e));

        // Act
        await _orderService.CreateOrderAsync(command);

        // Assert
        var @event = await eventReceived.Task.ConfigureAwait(false);
        Assert.IsNotNull(@event.AggregateId);
    }
}
```

### End-to-End Tests (Full Saga Flow)

```csharp
[TestClass]
public class OrderProcessingE2ETests : IAsyncLifetime
{
    private readonly PostgreSqlFixture _postgres = new();
    private readonly RabbitMqFixture _rabbitmq = new();
    private readonly StripeStubFixture _stripe = new();

    [TestMethod]
    public async Task HappyPath_Order_Confirmed_Successfully()
    {
        // Arrange
        var customerId = Guid.NewGuid();
        var productId = Guid.NewGuid();
        
        // Setup expectations
        _stripe.ExpectCharge(amount: 99.99m, status: "succeeded");
        var inventoryReserved = new TaskCompletionSource<StockReserved>();
        _rabbitmq.SubscribeTo<StockReserved>(e => inventoryReserved.SetResult(e));

        // Act
        var orderResponse = await _httpClient.PostAsJsonAsync("/orders", new
        {
            customerId,
            items = new[] { new { productId, quantity = 1, unitPrice = 99.99m } }
        });

        // Assert
        Assert.AreEqual(HttpStatusCode.Accepted, orderResponse.StatusCode);
        var orderId = (await orderResponse.Content.ReadAsAsync<dynamic>()).orderId;

        // Wait for saga to complete
        await Task.Delay(2000);
        
        var orderDetail = await _httpClient.GetAsync($"/orders/{orderId}");
        var order = await orderDetail.Content.ReadAsAsync<dynamic>();
        
        Assert.AreEqual("Confirmed", order.status);
        Assert.IsNotNull(order.payment.processedAt);
        Assert.IsNotNull(order.shipment.trackingNumber);
    }

    [TestMethod]
    public async Task FailurePath_PaymentDeclined_OrderCompensated()
    {
        // Arrange
        _stripe.ExpectCharge(amount: 99.99m, status: "declined");

        // Act
        var orderResponse = await _httpClient.PostAsJsonAsync("/orders", new { ... });
        var orderId = (await orderResponse.Content.ReadAsAsync<dynamic>()).orderId;

        // Wait for saga to complete
        await Task.Delay(1000);
        
        // Assert
        var orderDetail = await _httpClient.GetAsync($"/orders/{orderId}");
        var order = await orderDetail.Content.ReadAsAsync<dynamic>();
        
        Assert.AreEqual("Failed", order.status);
        Assert.AreEqual("payment_declined", order.failureReason);
    }
}
```

---

## Success Metrics

### Functional Metrics
- ✅ Happy path: Order → Payment → Inventory → Shipping → Notification (< 5 seconds)
- ✅ Failure recovery: Saga compensation runs within 10 seconds
- ✅ Idempotency: Duplicate webhook doesn't create duplicate charges
- ✅ Event sourcing: Complete audit trail of all order events

### Reliability Metrics
- ✅ Service availability: 99.9% uptime
- ✅ Message delivery: 99.99% (RabbitMQ + DLQ)
- ✅ Saga completion: 100% (compensation for all failures)
- ✅ Circuit breaker: Fails fast within 100ms when payment API down

### Performance Metrics
- ✅ Order creation: < 500ms (synchronous)
- ✅ Event propagation: < 1 second (async)
- ✅ Read queries: < 100ms (CQRS optimization)
- ✅ Webhook processing: < 2 seconds (external integrations)

### Observability Metrics
- ✅ Correlation ID: Every request traceable end-to-end
- ✅ Latency percentiles: p50, p95, p99
- ✅ Error rate: < 0.1%
- ✅ Queue depth: RabbitMQ/Service Bus backlog

---

## Implementation Roadmap

### Phase 1: Core Infrastructure (Weeks 1-2)
- [ ] Set up project structure and solution organization
- [ ] Create base classes: DomainEvent, AggregateRoot, DomainService
- [ ] Implement EventStore (EF Core append-only log)
- [ ] Set up PostgreSQL database schema
- [ ] Configure dependency injection (Autofac or Microsoft DI)
- [ ] Implement health check endpoints

### Phase 2: Order Service (Weeks 3-4)
- [ ] Design Order aggregate and value objects (DDD)
- [ ] Implement CreateOrder command and handler (CQRS)
- [ ] Create OrderCreated event
- [ ] Implement OrderViewModelProjection (CQRS read model)
- [ ] Add GetOrder and ListOrders queries
- [ ] Write unit tests for Order aggregate
- [ ] Write integration tests (EF Core, RabbitMQ)

### Phase 3: Messaging & Saga (Weeks 5-6)
- [ ] Set up RabbitMQ cluster (local Docker Compose first)
- [ ] Implement event publisher (RabbitMQ + Outbox Pattern)
- [ ] Create Saga Orchestrator service
- [ ] Implement OrderProcessingSaga state machine
- [ ] Add saga event handlers and step transitions
- [ ] Implement saga compensation logic
- [ ] Write E2E tests for happy path and compensation

### Phase 4: Payment Service (Weeks 7-8)
- [ ] Design Payment aggregate
- [ ] Integrate Stripe API with Circuit Breaker (Polly)
- [ ] Implement ProcessPaymentCommand
- [ ] Add PaymentProcessed and PaymentFailed events
- [ ] Implement RefundPayment (compensation command)
- [ ] Handle Stripe webhooks (charge.succeeded, charge.failed)
- [ ] Write tests for payment retry logic

### Phase 5: Inventory & Shipping Services (Weeks 9-10)
- [ ] Design Inventory aggregate and ShipmentReservation
- [ ] Implement ReserveStock and ReleaseStock commands
- [ ] Design Shipment aggregate
- [ ] Integrate FedEx API with Circuit Breaker
- [ ] Implement CreateShipment command
- [ ] Handle FedEx webhooks (shipment status updates)
- [ ] Write integration tests

### Phase 6: Notification Service & Webhooks (Weeks 11-12)
- [ ] Design Notification aggregate
- [ ] Integrate Mailgun for email
- [ ] Integrate Twilio for SMS
- [ ] Implement webhook receiver for external events
- [ ] Add webhook signature validation
- [ ] Implement idempotency key deduplication
- [ ] Write tests for webhook handlers

### Phase 7: API Gateway & Resilience (Weeks 13-14)
- [ ] Set up Kong or Ocelot API Gateway
- [ ] Implement authentication (JWT) in gateway
- [ ] Add rate limiting middleware
- [ ] Implement request routing to microservices
- [ ] Add circuit breaker at gateway level
- [ ] Implement request correlation ID middleware
- [ ] Write load testing

### Phase 8: Containerization & Kubernetes (Weeks 15-16)
- [ ] Create Dockerfile for each service (multi-stage)
- [ ] Set up docker-compose.yml for local development
- [ ] Create Kubernetes deployment manifests
- [ ] Deploy to minikube locally
- [ ] Set up Kubernetes namespaces and secrets
- [ ] Implement health checks and probes
- [ ] Configure autoscaling (HPA)

### Phase 9: Observability & Monitoring (Weeks 17-18)
- [ ] Implement structured logging (Serilog)
- [ ] Set up Elasticsearch for log aggregation
- [ ] Add Prometheus metrics
- [ ] Configure Grafana dashboards
- [ ] Implement distributed tracing (Jaeger + OpenTelemetry)
- [ ] Add custom business metrics (orders/min, saga success rate)
- [ ] Set up alerting

### Phase 10: Azure Service Bus & Failover (Weeks 19-20)
- [ ] Set up Azure Service Bus topics and subscriptions
- [ ] Implement failover publisher (RabbitMQ → Service Bus)
- [ ] Add health check for broker failover
- [ ] Implement dead-letter queue processing
- [ ] Write tests for failover scenarios
- [ ] Document runbook for broker failure

### Phase 11: Advanced Features (Weeks 21-22)
- [ ] Implement event snapshots (for long-running sagas)
- [ ] Add saga pause/resume capability
- [ ] Implement idempotency store for all commands
- [ ] Add request/response caching layer (Redis)
- [ ] Implement analytics projection
- [ ] Add admin API for saga inspection/recovery

### Phase 12: Documentation & Polish (Week 23-24)
- [ ] Write API documentation (Swagger/OpenAPI)
- [ ] Create decision log (ADRs)
- [ ] Write deployment guide
- [ ] Create troubleshooting guide
- [ ] Record architecture walkthrough video
- [ ] Prepare GitHub repository
- [ ] Create README with badges and quick start

---

## Conclusion

This comprehensive PRD outlines a production-ready e-commerce order processing platform that demonstrates mastery of 10+ advanced architectural patterns. Each pattern is intentionally chosen to solve a specific business or technical problem, making this a compelling portfolio piece that goes beyond resume buzzwords.

The system showcases:
- **Event-Driven Architecture:** Services communicate via immutable events
- **Domain-Driven Design:** Clear bounded contexts with ubiquitous language
- **CQRS:** Separated read/write models optimized independently
- **Saga Pattern:** Distributed transactions with compensation
- **Webhooks:** Real-time external system integration
- **Circuit Breakers:** Resilience and graceful degradation
- **API Gateway:** Single entry point with centralized concerns
- **RabbitMQ + Azure Service Bus:** Multiple messaging transports with failover
- **Docker + Kubernetes:** Modern containerized deployment at scale

This is not just a system that uses patterns—it's a system where each pattern solves a real problem and integrates cleanly with the others. That's what separates a portfolio piece from production-grade software.

---

**Next Steps:**
1. Clone this PRD into your GitHub repo
2. Begin Phase 1: Core Infrastructure setup
3. Track progress with GitHub Issues/Projects
4. Commit frequently with clear commit messages
5. Document decisions in DECISION_LOG.md
