BEGIN TRANSACTION;
CREATE TABLE `BankHolidays` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `name` VARCHAR(255) NOT NULL, `date` DATETIME NOT NULL, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "BankHolidays" VALUES(1,'New Year''s Day','2023-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(2,'New Year''s Day (substitute day)','2023-01-02 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(3,'Good Friday','2023-04-07 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(4,'Easter Sunday','2023-04-09 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(5,'Easter Monday','2023-04-10 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(6,'Early May bank holiday','2023-05-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(7,'Spring bank holiday','2023-05-29 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(8,'Christmas Day','2023-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(9,'Boxing Day','2023-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(10,'New Year''s Day','2024-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(11,'Good Friday','2024-03-29 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(12,'Easter Sunday','2024-03-31 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(13,'Easter Monday','2024-04-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(14,'Early May bank holiday','2024-05-06 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(15,'Spring bank holiday','2024-05-27 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(16,'Christmas Day','2024-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(17,'Boxing Day','2024-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(18,'New Year''s Day','2025-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(19,'Good Friday','2025-04-18 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(20,'Easter Sunday','2025-04-20 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(21,'Easter Monday','2025-04-21 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(22,'Early May bank holiday','2025-05-05 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(23,'Spring bank holiday','2025-05-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(24,'Christmas Day','2025-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(25,'Boxing Day','2025-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(26,'New Year''s Day','2026-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(27,'Good Friday','2026-04-03 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(28,'Easter Monday','2026-04-06 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(29,'Early May bank holiday','2026-05-04 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(30,'Spring bank holiday','2026-05-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(31,'Summer bank holiday','2026-08-31 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(32,'Christmas Day','2026-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(33,'Boxing Day (substitute day)','2026-12-28 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(34,'New Year''s Day','2027-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "BankHolidays" VALUES(35,'New Year''s Day','2023-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(36,'New Year''s Day (substitute day)','2023-01-02 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(37,'Good Friday','2023-04-07 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(38,'Easter Sunday','2023-04-09 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(39,'Easter Monday','2023-04-10 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(40,'Early May bank holiday','2023-05-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(41,'Spring bank holiday','2023-05-29 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(42,'Christmas Day','2023-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(43,'Boxing Day','2023-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(44,'New Year''s Day','2024-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(45,'Good Friday','2024-03-29 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(46,'Easter Sunday','2024-03-31 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(47,'Easter Monday','2024-04-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(48,'Early May bank holiday','2024-05-06 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(49,'Spring bank holiday','2024-05-27 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(50,'Christmas Day','2024-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(51,'Boxing Day','2024-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(52,'New Year''s Day','2025-01-01 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(53,'Good Friday','2025-04-18 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(54,'Easter Sunday','2025-04-20 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(55,'Easter Monday','2025-04-21 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(56,'Early May bank holiday','2025-05-05 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(57,'Spring bank holiday','2025-05-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(58,'Christmas Day','2025-12-25 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "BankHolidays" VALUES(59,'Boxing Day','2025-12-26 00:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
CREATE TABLE `Companies` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `name` VARCHAR(255) NOT NULL, `country` VARCHAR(255) NOT NULL, `start_of_new_year` INTEGER NOT NULL, `share_all_absences` TINYINT(1) NOT NULL DEFAULT 0, `is_team_view_hidden` TINYINT(1) NOT NULL DEFAULT 0, `ldap_auth_enabled` TINYINT(1) NOT NULL DEFAULT 0, `ldap_auth_config` VARCHAR(255), `date_format` VARCHAR(255) NOT NULL DEFAULT 'YYYY-MM-DD', `company_wide_message` TEXT DEFAULT NULL, `mode` INTEGER NOT NULL DEFAULT 1, `timezone` TEXT DEFAULT 'Europe/London', `integration_api_enabled` TINYINT(1) NOT NULL DEFAULT 0, `integration_api_token` UUID NOT NULL, `carry_over` INTEGER NOT NULL DEFAULT 0, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL);
INSERT INTO "Companies" VALUES(1,'Greenleaf Foods','GB',1,0,0,0,NULL,'YYYY-MM-DD',NULL,1,'Europe/London',0,'00000000-0000-4000-8000-000000000001',0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00');
INSERT INTO "Companies" VALUES(2,'Bluebird Travel','GB',1,0,0,0,NULL,'DD/MM/YYYY',NULL,1,'Europe/London',0,'00000000-0000-4000-8000-000000000002',0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00');
CREATE TABLE `DepartmentSupervisor` (`created_at` DATETIME NOT NULL, `department_id` INTEGER NOT NULL NOT NULL REFERENCES `Departments` (`id`) ON DELETE CASCADE ON UPDATE CASCADE, `user_id` INTEGER NOT NULL REFERENCES `Users` (`id`) ON DELETE CASCADE ON UPDATE CASCADE, PRIMARY KEY (`department_id`, `user_id`));
INSERT INTO "DepartmentSupervisor" VALUES('2026-12-15 10:00:00.000 +00:00',2,3);
CREATE TABLE `Departments` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `name` VARCHAR(255) NOT NULL, `allowance` INTEGER NOT NULL DEFAULT 20, `include_public_holidays` TINYINT(1) NOT NULL DEFAULT 1, `is_accrued_allowance` TINYINT(1) NOT NULL DEFAULT 0, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `bossId` INTEGER);
INSERT INTO "Departments" VALUES(1,'Sales',20,1,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,1);
INSERT INTO "Departments" VALUES(2,'Kitchen',25,1,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "Departments" VALUES(3,'Delivery',22,1,1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "Departments" VALUES(4,'Sales',20,1,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2,8);
CREATE TABLE `EmailAudit` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `email` VARCHAR(255) NOT NULL, `subject` TEXT NOT NULL, `body` TEXT NOT NULL, `created_at` DATETIME NOT NULL, `company_id` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `user_id` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "EmailAudit" VALUES(1,'asha@example.com','Registration completed','Hello Asha,

Thank you for registering a new account on TimeOff.Management
[http://app.timeoff.management]

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,1);
INSERT INTO "EmailAudit" VALUES(2,'ben@example.com','New TimeOff.Management account for Ben Carter','Hello Ben,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(3,'clara@example.com','New TimeOff.Management account for Clara Novak','Hello Clara,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(4,'dev@example.com','New TimeOff.Management account for Dev Patel','Hello Dev,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "EmailAudit" VALUES(5,'elena@example.com','New TimeOff.Management account for Elena Rossi','Hello Elena,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(6,'femi@example.com','New TimeOff.Management account for Femi Okoro','Hello Femi,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(7,'grace@example.com','New TimeOff.Management account for Grace Lin','Hello Grace,

Asha Menon just registered new account for you as an employee of Greenleaf Foods
.

Please contact Asha about your new password and login at TimeOff.Management
[http://app.timeoff.management]

Alternatively follow the link below to set a new password:Set new password

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,7);
INSERT INTO "EmailAudit" VALUES(8,'ivan@example.com','Registration completed','Hello Ivan,

Thank you for registering a new account on TimeOff.Management
[http://app.timeoff.management]

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',2,8);
INSERT INTO "EmailAudit" VALUES(9,'ben@example.com','Leave request is awaiting decision','Hello Ben Carter,

Your leave request Holiday from 2026-12-29 to 2026-12-31 was sent to Ben Carter.

Comment: Family visit

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(10,'ben@example.com','New leave request','Hello Ben Carter,

Ben Carter sent new leave request Holiday from 2026-12-29 to 2026-12-31.

Comment: Family visit

This year Ben Carter has taken 0 days from holiday allowance. While 25 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(11,'clara@example.com','New leave request','Hello Clara Novak,

Ben Carter sent new leave request Holiday from 2026-12-29 to 2026-12-31.

Comment: Family visit

This year Ben Carter has taken 0 days from holiday allowance. While 25 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(12,'clara@example.com','Leave request is awaiting decision','Hello Clara Novak,

Your leave request Holiday from 2026-08-03 to 2026-08-14 was sent to Ben Carter.

Comment: Summer break

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(13,'clara@example.com','New leave request','Hello Clara Novak,

Clara Novak sent new leave request Holiday from 2026-08-03 to 2026-08-14.

Comment: Summer break

This year Clara Novak has taken 0 days from holiday allowance. While 30 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(14,'ben@example.com','New leave request','Hello Ben Carter,

Clara Novak sent new leave request Holiday from 2026-08-03 to 2026-08-14.

Comment: Summer break

This year Clara Novak has taken 0 days from holiday allowance. While 30 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(15,'clara@example.com','Leave request is awaiting decision','Hello Clara Novak,

Your leave request Sick Leave from 2026-10-06 to 2026-10-07 was sent to Ben
Carter.

Comment: Flu

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(16,'ben@example.com','New leave request','Hello Ben Carter,

Clara Novak sent new leave request Sick Leave from 2026-10-06 to 2026-10-07.

Comment: Flu

This year Clara Novak has taken 0 days from holiday allowance. While 30 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(17,'clara@example.com','New leave request','Hello Clara Novak,

Clara Novak sent new leave request Sick Leave from 2026-10-06 to 2026-10-07.

Comment: Flu

This year Clara Novak has taken 0 days from holiday allowance. While 30 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(18,'dev@example.com','Leave request is awaiting decision','Hello Dev Patel,

Your leave request Holiday from 2026-11-13 (morning) to 2026-11-13 (morning) was
sent to Ben Carter.

Comment: Dentist

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "EmailAudit" VALUES(19,'ben@example.com','New leave request','Hello Ben Carter,

Dev Patel sent new leave request Holiday from 2026-11-13 (morning) to 2026-11-13
(morning).

Comment: Dentist

This year Dev Patel has taken 0 days from holiday allowance. While 13 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(20,'clara@example.com','New leave request','Hello Clara Novak,

Dev Patel sent new leave request Holiday from 2026-11-13 (morning) to 2026-11-13
(morning).

Comment: Dentist

This year Dev Patel has taken 0 days from holiday allowance. While 13 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(21,'femi@example.com','Leave request is awaiting decision','Hello Femi Okoro,

Your leave request Holiday from 2026-12-24 (afternoon) to 2026-12-24 (afternoon)
was sent to Elena Rossi.

Comment: Travel

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(22,'elena@example.com','New leave request','Hello Elena Rossi,

Femi Okoro sent new leave request Holiday from 2026-12-24 (afternoon) to
2026-12-24 (afternoon).

Comment: Travel

This year Femi Okoro has taken 0 days from holiday allowance. While 21 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(23,'elena@example.com','Leave request is awaiting decision','Hello Elena Rossi,

Your leave request Holiday from 2026-05-18 to 2026-05-26 was sent to Elena
Rossi.

Comment: Wedding

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(24,'elena@example.com','New leave request','Hello Elena Rossi,

Elena Rossi sent new leave request Holiday from 2026-05-18 to 2026-05-26.

Comment: Wedding

This year Elena Rossi has taken 0 days from holiday allowance. While 21 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(25,'grace@example.com','New leave was added','Hello Grace Lin,

Your new leave Holiday from 2026-09-07 to 2026-09-11 was added and auto
approved.

Comment: Trip

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,7);
INSERT INTO "EmailAudit" VALUES(26,'asha@example.com','New leave was added and auto approved.','Hello Asha Menon,

Grace Lin added new leave Holiday from 2026-09-07 to 2026-09-11.

Comment: Trip

There is no need to approve/reject leaves from Grace Lin.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,1);
INSERT INTO "EmailAudit" VALUES(27,'femi@example.com','Leave request is awaiting decision','Hello Femi Okoro,

Your leave request Holiday from 2026-08-27 to 2026-09-02 was sent to Elena
Rossi.

Comment: Beach

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(28,'elena@example.com','New leave request','Hello Elena Rossi,

Femi Okoro sent new leave request Holiday from 2026-08-27 to 2026-09-02.

Comment: Beach

This year Femi Okoro has taken 0 days from holiday allowance. While 21 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(29,'ben@example.com','Leave request decision is made','Hello Ben Carter,

 

Comment: Family visit

You just processed leave request Holiday from 2026-12-29 to 2026-12-31 for Ben
Carter: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(30,'ben@example.com','Leave request was accepted','Hello Ben Carter,

Comment: Family visit

Ben Carter decided to approve your leave request Holiday from 2026-12-29 to
2026-12-31.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(31,'ben@example.com','Leave request decision is made','Hello Ben Carter,

 

Comment: Dentist

You just processed leave request Holiday from 2026-11-13 (morning) to 2026-11-13
(morning) for Dev Patel: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(32,'dev@example.com','Leave request was accepted','Hello Dev Patel,

Comment: Dentist

Ben Carter decided to approve your leave request Holiday from 2026-11-13
(morning) to 2026-11-13 (morning).

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "EmailAudit" VALUES(33,'ben@example.com','Leave request decision is made','Hello Ben Carter,

 

Comment: Flu

You just processed leave request Sick Leave from 2026-10-06 to 2026-10-07 for
Clara Novak: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(34,'clara@example.com','Leave request was accepted','Hello Clara Novak,

Comment: Flu

Ben Carter decided to approve your leave request Sick Leave from 2026-10-06 to
2026-10-07.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(35,'ben@example.com','Leave request decision is made','Hello Ben Carter,

 

Comment: Summer break

You just processed leave request Holiday from 2026-08-03 to 2026-08-14 for Clara
Novak: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(36,'clara@example.com','Leave request was accepted','Hello Clara Novak,

Comment: Summer break

Ben Carter decided to approve your leave request Holiday from 2026-08-03 to
2026-08-14.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(37,'elena@example.com','Leave request decision is made','Hello Elena Rossi,

 

Comment: Travel

You just processed leave request Holiday from 2026-12-24 (afternoon) to
2026-12-24 (afternoon) for Femi Okoro: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(38,'femi@example.com','Leave request was accepted','Hello Femi Okoro,

Comment: Travel

Elena Rossi decided to approve your leave request Holiday from 2026-12-24
(afternoon) to 2026-12-24 (afternoon).

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(39,'elena@example.com','Leave request decision is made','Hello Elena Rossi,

 

Comment: Beach

You just processed leave request Holiday from 2026-08-27 to 2026-09-02 for Femi
Okoro: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(40,'femi@example.com','Leave request was accepted','Hello Femi Okoro,

Comment: Beach

Elena Rossi decided to approve your leave request Holiday from 2026-08-27 to
2026-09-02.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(41,'elena@example.com','Leave request decision is made','Hello Elena Rossi,

 

Comment: Wedding

You just processed leave request Holiday from 2026-05-18 to 2026-05-26 for Elena
Rossi: to approve.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(42,'elena@example.com','Leave request was accepted','Hello Elena Rossi,

Comment: Wedding

Elena Rossi decided to approve your leave request Holiday from 2026-05-18 to
2026-05-26.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(43,'clara@example.com','Leave request is awaiting decision','Hello Clara Novak,

Your leave request Holiday from 2026-12-29 to 2026-12-30 was sent to Ben Carter.

Comment: Long weekend

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(44,'ben@example.com','New leave request','Hello Ben Carter,

Clara Novak sent new leave request Holiday from 2026-12-29 to 2026-12-30.

Comment: Long weekend

This year Clara Novak has taken 10 days from holiday allowance. While 20 days
are still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(45,'clara@example.com','New leave request','Hello Clara Novak,

Clara Novak sent new leave request Holiday from 2026-12-29 to 2026-12-30.

Comment: Long weekend

This year Clara Novak has taken 10 days from holiday allowance. While 20 days
are still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(46,'dev@example.com','Leave request is awaiting decision','Hello Dev Patel,

Your leave request Holiday from 2026-12-31 to 2026-12-31 was sent to Ben Carter.

Comment: New Year

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "EmailAudit" VALUES(47,'ben@example.com','New leave request','Hello Ben Carter,

Dev Patel sent new leave request Holiday from 2026-12-31 to 2026-12-31.

Comment: New Year

This year Dev Patel has taken 0.5 days from holiday allowance. While 12.5 days
are still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "EmailAudit" VALUES(48,'clara@example.com','New leave request','Hello Clara Novak,

Dev Patel sent new leave request Holiday from 2026-12-31 to 2026-12-31.

Comment: New Year

This year Dev Patel has taken 0.5 days from holiday allowance. While 12.5 days
are still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "EmailAudit" VALUES(49,'femi@example.com','Leave request is awaiting decision','Hello Femi Okoro,

Your leave request Holiday from 2026-12-30 to 2026-12-31 was sent to Elena
Rossi.

Comment: Moving house

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "EmailAudit" VALUES(50,'elena@example.com','New leave request','Hello Elena Rossi,

Femi Okoro sent new leave request Holiday from 2026-12-30 to 2026-12-31.

Comment: Moving house

This year Femi Okoro has taken 3.5 days from holiday allowance. While 17.5 days
are still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "EmailAudit" VALUES(51,'grace@example.com','Leave request is awaiting decision','Hello Grace Lin,

Your leave request Holiday from 2026-12-21 to 2026-12-21 was sent to Asha Menon.

Comment: Day off

There will be another email upon decision.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,7);
INSERT INTO "EmailAudit" VALUES(52,'asha@example.com','New leave request','Hello Asha Menon,

Grace Lin sent new leave request Holiday from 2026-12-21 to 2026-12-21.

Comment: Day off

This year Grace Lin has taken 5 days from holiday allowance. While 15 days are
still available.

Please visit Pending requests [http://app.timeoff.management/requests/] page to
approve or reject outstanding requests.

Thanks

Sent by TimeOff.Management [http://timeoff.management]','2026-12-15 10:00:00.000 +00:00',1,1);
CREATE TABLE `LeaveTypes` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `name` VARCHAR(255) NOT NULL, `color` VARCHAR(255) NOT NULL DEFAULT '#ffffff', `use_allowance` TINYINT(1) NOT NULL DEFAULT 1, `limit` INTEGER NOT NULL DEFAULT 0, `sort_order` INTEGER NOT NULL DEFAULT 0, `auto_approve` TINYINT(1) NOT NULL DEFAULT 0, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "LeaveTypes" VALUES(1,'Holiday','#22AA66',1,0,0,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "LeaveTypes" VALUES(2,'Sick Leave','#459FF3',0,10,0,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1);
INSERT INTO "LeaveTypes" VALUES(3,'Holiday','#22AA66',1,0,0,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
INSERT INTO "LeaveTypes" VALUES(4,'Sick Leave','#459FF3',0,10,0,0,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2);
CREATE TABLE `Leaves` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `status` INTEGER NOT NULL, `employee_comment` VARCHAR(255), `approver_comment` VARCHAR(255), `decided_at` DATETIME, `date_start` DATETIME NOT NULL, `day_part_start` INTEGER NOT NULL DEFAULT 1, `date_end` DATETIME NOT NULL, `day_part_end` INTEGER NOT NULL DEFAULT 1, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `userId` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `approverId` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `leaveTypeId` INTEGER REFERENCES `LeaveTypes` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "Leaves" VALUES(1,2,'Family visit',NULL,NULL,'2026-12-29 00:00:00.000 +00:00',1,'2026-12-31 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2,2,1);
INSERT INTO "Leaves" VALUES(2,2,'Summer break',NULL,NULL,'2026-08-03 00:00:00.000 +00:00',1,'2026-08-14 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',3,2,1);
INSERT INTO "Leaves" VALUES(3,2,'Flu',NULL,NULL,'2026-10-06 00:00:00.000 +00:00',1,'2026-10-07 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',3,2,2);
INSERT INTO "Leaves" VALUES(4,2,'Dentist',NULL,NULL,'2026-11-13 00:00:00.000 +00:00',2,'2026-11-13 00:00:00.000 +00:00',2,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',4,2,1);
INSERT INTO "Leaves" VALUES(5,2,'Travel',NULL,NULL,'2026-12-24 00:00:00.000 +00:00',3,'2026-12-24 00:00:00.000 +00:00',3,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',6,5,1);
INSERT INTO "Leaves" VALUES(6,2,'Wedding',NULL,NULL,'2026-05-18 00:00:00.000 +00:00',1,'2026-05-26 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',5,5,1);
INSERT INTO "Leaves" VALUES(7,2,'Trip',NULL,NULL,'2026-09-07 00:00:00.000 +00:00',1,'2026-09-11 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',7,1,1);
INSERT INTO "Leaves" VALUES(8,2,'Beach',NULL,NULL,'2026-08-27 00:00:00.000 +00:00',1,'2026-09-02 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',6,5,1);
INSERT INTO "Leaves" VALUES(9,1,'Long weekend',NULL,NULL,'2026-12-29 00:00:00.000 +00:00',1,'2026-12-30 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',3,2,1);
INSERT INTO "Leaves" VALUES(10,1,'New Year',NULL,NULL,'2026-12-31 00:00:00.000 +00:00',1,'2026-12-31 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',4,2,1);
INSERT INTO "Leaves" VALUES(11,1,'Moving house',NULL,NULL,'2026-12-30 00:00:00.000 +00:00',1,'2026-12-31 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',6,5,1);
INSERT INTO "Leaves" VALUES(12,1,'Day off',NULL,NULL,'2026-12-21 00:00:00.000 +00:00',1,'2026-12-21 00:00:00.000 +00:00',1,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',7,1,1);
CREATE TABLE `Sessions` (`sid` VARCHAR(255) PRIMARY KEY, `expires` DATETIME, `data` TEXT, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL);
CREATE TABLE `UserFeeds` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `name` VARCHAR(255) NOT NULL, `feed_token` VARCHAR(255) NOT NULL, `type` TEXT NOT NULL, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `userId` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "UserFeeds" VALUES(1,'Calendar Feed','00000000-0000-4000-8000-000000000003','calendar','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',4);
INSERT INTO "UserFeeds" VALUES(2,'Calendar Feed','00000000-0000-4000-8000-000000000004','teamview','2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',4);
CREATE TABLE `Users` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `email` VARCHAR(255) NOT NULL, `password` VARCHAR(255) NOT NULL, `name` VARCHAR(255) NOT NULL, `lastname` VARCHAR(255) NOT NULL, `activated` TINYINT(1) NOT NULL DEFAULT 0, `admin` TINYINT(1) NOT NULL DEFAULT 0, `auto_approve` TINYINT(1) NOT NULL DEFAULT 0, `start_date` DATETIME NOT NULL, `end_date` DATETIME DEFAULT NULL, `createdAt` DATETIME NOT NULL, `updatedAt` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `DepartmentId` INTEGER REFERENCES `Departments` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "Users" VALUES(1,'asha@example.com','699534c08401c725cdcf5b59a4dfb367','Asha','Menon',1,1,0,'2018-04-02 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,1);
INSERT INTO "Users" VALUES(2,'ben@example.com','699534c08401c725cdcf5b59a4dfb367','Ben','Carter',1,0,0,'2021-03-01 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "Users" VALUES(3,'clara@example.com','699534c08401c725cdcf5b59a4dfb367','Clara','Novak',1,0,0,'2023-06-12 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "Users" VALUES(4,'dev@example.com','699534c08401c725cdcf5b59a4dfb367','Dev','Patel',1,0,0,'2026-07-01 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "Users" VALUES(5,'elena@example.com','699534c08401c725cdcf5b59a4dfb367','Elena','Rossi',1,0,0,'2019-01-14 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "Users" VALUES(6,'femi@example.com','699534c08401c725cdcf5b59a4dfb367','Femi','Okoro',1,0,0,'2024-09-02 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "Users" VALUES(7,'grace@example.com','699534c08401c725cdcf5b59a4dfb367','Grace','Lin',1,0,1,'2022-11-07 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',1,1);
INSERT INTO "Users" VALUES(8,'ivan@example.com','699534c08401c725cdcf5b59a4dfb367','Ivan','Horvat',0,1,0,'2018-04-02 00:00:00.000 +00:00',NULL,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',2,4);
CREATE TABLE `audit` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `entityType` VARCHAR(255) NOT NULL, `entityId` INTEGER NOT NULL, `attribute` VARCHAR(255) NOT NULL, `oldValue` VARCHAR(255), `newValue` VARCHAR(255), `at` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `byUserId` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
CREATE TABLE `comment` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `entityType` VARCHAR(255) NOT NULL, `entityId` INTEGER NOT NULL, `comment` VARCHAR(255) NOT NULL, `at` DATETIME NOT NULL, `companyId` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `byUserId` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "comment" VALUES(1,'LEAVE',1,'Family visit','2026-12-15 10:00:00.000 +00:00',1,2);
INSERT INTO "comment" VALUES(2,'LEAVE',2,'Summer break','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "comment" VALUES(3,'LEAVE',3,'Flu','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "comment" VALUES(4,'LEAVE',4,'Dentist','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "comment" VALUES(5,'LEAVE',5,'Travel','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "comment" VALUES(6,'LEAVE',6,'Wedding','2026-12-15 10:00:00.000 +00:00',1,5);
INSERT INTO "comment" VALUES(7,'LEAVE',7,'Trip','2026-12-15 10:00:00.000 +00:00',1,7);
INSERT INTO "comment" VALUES(8,'LEAVE',8,'Beach','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "comment" VALUES(9,'LEAVE',9,'Long weekend','2026-12-15 10:00:00.000 +00:00',1,3);
INSERT INTO "comment" VALUES(10,'LEAVE',10,'New Year','2026-12-15 10:00:00.000 +00:00',1,4);
INSERT INTO "comment" VALUES(11,'LEAVE',11,'Moving house','2026-12-15 10:00:00.000 +00:00',1,6);
INSERT INTO "comment" VALUES(12,'LEAVE',12,'Day off','2026-12-15 10:00:00.000 +00:00',1,7);
CREATE TABLE `schedule` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `monday` INTEGER NOT NULL DEFAULT 1, `tuesday` INTEGER NOT NULL DEFAULT 1, `wednesday` INTEGER NOT NULL DEFAULT 1, `thursday` INTEGER NOT NULL DEFAULT 1, `friday` INTEGER NOT NULL DEFAULT 1, `saturday` INTEGER NOT NULL DEFAULT 2, `sunday` INTEGER NOT NULL DEFAULT 2, `created_at` DATETIME NOT NULL, `updated_at` DATETIME NOT NULL, `company_id` INTEGER REFERENCES `Companies` (`id`) ON DELETE SET NULL ON UPDATE CASCADE, `user_id` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "schedule" VALUES(1,1,1,1,1,2,2,2,'2026-12-15 10:00:00.000 +00:00','2026-12-15 10:00:00.000 +00:00',NULL,6);
CREATE TABLE `user_allowance_adjustment` (`id` INTEGER PRIMARY KEY AUTOINCREMENT, `year` INTEGER NOT NULL DEFAULT '2026', `adjustment` INTEGER NOT NULL DEFAULT 0, `carried_over_allowance` INTEGER NOT NULL DEFAULT 0, `created_at` DATETIME NOT NULL, `user_id` INTEGER REFERENCES `Users` (`id`) ON DELETE SET NULL ON UPDATE CASCADE);
INSERT INTO "user_allowance_adjustment" VALUES(1,2026,2,3,'2026-12-15 10:00:00.000 +00:00',3);
CREATE INDEX `companies_id` ON `Companies` (`id`);
CREATE INDEX `departments_company_id` ON `Departments` (`companyId`);
CREATE INDEX `departments_id` ON `Departments` (`id`);
CREATE INDEX `users_company_id` ON `Users` (`companyId`);
CREATE INDEX `users_lastname` ON `Users` (`lastname`);
CREATE INDEX `bank_holidays_company_id` ON `BankHolidays` (`companyId`);
CREATE INDEX `department_supervisor_department_id` ON `DepartmentSupervisor` (`department_id`);
CREATE INDEX `department_supervisor_user_id` ON `DepartmentSupervisor` (`user_id`);
CREATE INDEX `email_audit_created_at` ON `EmailAudit` (`created_at`);
CREATE INDEX `email_audit_user_id` ON `EmailAudit` (`user_id`);
CREATE INDEX `leaves_user_id` ON `Leaves` (`userId`);
CREATE INDEX `leaves_leave_type_id` ON `Leaves` (`leaveTypeId`);
CREATE INDEX `leaves_approver_id` ON `Leaves` (`approverId`);
CREATE INDEX `schedule_user_id` ON `schedule` (`user_id`);
CREATE INDEX `schedule_company_id` ON `schedule` (`company_id`);
CREATE UNIQUE INDEX `user_allowance_adjustment_user_id_year` ON `user_allowance_adjustment` (`user_id`, `year`);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('Companies',2);
INSERT INTO "sqlite_sequence" VALUES('BankHolidays',59);
INSERT INTO "sqlite_sequence" VALUES('LeaveTypes',4);
INSERT INTO "sqlite_sequence" VALUES('Departments',4);
INSERT INTO "sqlite_sequence" VALUES('Users',8);
INSERT INTO "sqlite_sequence" VALUES('EmailAudit',52);
INSERT INTO "sqlite_sequence" VALUES('schedule',1);
INSERT INTO "sqlite_sequence" VALUES('user_allowance_adjustment',1);
INSERT INTO "sqlite_sequence" VALUES('Leaves',12);
INSERT INTO "sqlite_sequence" VALUES('comment',12);
INSERT INTO "sqlite_sequence" VALUES('UserFeeds',2);
COMMIT;
